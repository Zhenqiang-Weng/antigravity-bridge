"""Antigravity local runtime client (executed inside the Antigravity Sidecar).

Uses ONLY documented Antigravity local interfaces:
  - ConversationService over Connect HTTP+JSON (`ANTIGRAVITY_LS_ADDRESS` + `ANTIGRAVITY_CSRF_TOKEN`)
  - `agentapi` CLI (`send-message`, `new-conversation`, `get-conversation-metadata`)
  - Project configs (`~/.gemini/config/projects/*.json`)
  - Transcript logs (`~/.gemini/antigravity/brain/<id>/.system_generated/logs/transcript.jsonl`)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import BridgeConfig, load_config

RUN_STATE_MAP = {
    "RUN_STATE_RUNNING": "running",
    "RUN_STATE_IDLE": "idle",
    "RUN_STATE_CANCELLING": "cancelling",
    "RUN_STATE_UNSPECIFIED": "unknown",
}

ACTIVE_RUN_STATES = {"RUN_STATE_RUNNING", "RUN_STATE_CANCELLING"}

_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)


def _file_uri_to_path(uri: str) -> str:
    if not uri:
        return ""
    if uri.startswith("file://"):
        parsed = urllib.parse.urlparse(uri)
        return urllib.parse.unquote(parsed.path)
    return uri


def _parse_rfc3339(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        norm = ts.replace("Z", "+00:00")
        return datetime.fromisoformat(norm).timestamp()
    except ValueError:
        return None


def _clean_user_prompt(raw: str) -> str:
    if not raw:
        return ""
    m = _USER_REQ_RE.search(raw)
    if m:
        return m.group(1).strip()
    return raw.strip()


def _truncate(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    return text[:max_chars] + f"... [truncated {len(text) - max_chars} chars]"


class AntigravityLocalClient:
    """Wraps documented Antigravity ConversationService & agentapi inside the sidecar."""

    def __init__(self, config: BridgeConfig | None = None) -> None:
        self.config = config or load_config()
        self.ls_address: str = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        self.csrf_token: str = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
        self.ls_version: str = os.environ.get("ANTIGRAVITY_LS_VERSION", "").strip()
        self.agentapi_bin: str = self._resolve_agentapi(self.config)
        self._no_proxy_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @staticmethod
    def _resolve_agentapi(cfg: BridgeConfig) -> str:
        if cfg.agentapi_bin:
            candidate = Path(cfg.agentapi_bin).expanduser()
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
            found_explicit = shutil.which(cfg.agentapi_bin)
            if found_explicit and os.access(found_explicit, os.X_OK):
                return found_explicit
            return ""
        found = shutil.which("agentapi")
        if found and os.access(found, os.X_OK):
            return found
        if cfg.default_agentapi_bin.is_file() and os.access(cfg.default_agentapi_bin, os.X_OK):
            return str(cfg.default_agentapi_bin)
        return ""

    def has_conversation_service(self) -> bool:
        return bool(self.ls_address and self.csrf_token)

    def _call_conversation_service(
        self, method: str, payload: dict[str, Any], timeout: float | None = None
    ) -> dict[str, Any]:
        if not self.ls_address or not self.csrf_token:
            raise RuntimeError(
                "ConversationService environment variables (ANTIGRAVITY_LS_ADDRESS / "
                "ANTIGRAVITY_CSRF_TOKEN) are not present in the sidecar environment."
            )
        url = f"http://{self.ls_address}/product.v1.ConversationService/{method}"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": self.csrf_token,
            },
        )
        eff_timeout = timeout if timeout is not None else self.config.client_timeout_s
        open_kwargs: dict[str, Any] = {"timeout": eff_timeout} if eff_timeout is not None else {}
        try:
            with self._no_proxy_opener.open(req, **open_kwargs) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                pass
            raise RuntimeError(f"ConversationService/{method} HTTP {exc.code}: {err_body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"ConversationService/{method} connection failed: {exc.reason}") from exc

    def _run_agentapi(self, args: list[str], timeout: float | None = None) -> tuple[int, str, str]:
        if not self.agentapi_bin:
            raise RuntimeError(
                "`agentapi` binary was not found on PATH, ANTIGRAVITY_AGENTAPI_BIN, "
                f"or {self.config.default_agentapi_bin}."
            )
        eff_timeout = timeout if timeout is not None else self.config.send_timeout_s
        proc = subprocess.run(
            [self.agentapi_bin, *args],
            capture_output=True,
            text=True,
            timeout=eff_timeout,
            check=False,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    # ------------------------------------------------------------------
    # Projects catalog (~/.gemini/config/projects/*.json)
    # ------------------------------------------------------------------

    def list_projects(self) -> list[dict[str, Any]]:
        projects: list[dict[str, Any]] = []
        projects_dir = self.config.projects_dir
        if not projects_dir.is_dir():
            return projects
        for path in sorted(projects_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            pid = str(data.get("id") or path.stem)
            name = str(data.get("name") or pid)
            ws_paths: list[str] = []
            res_list = ((data.get("projectResources") or {}).get("resources")) or []
            for res in res_list:
                if not isinstance(res, dict):
                    continue
                for key in ("gitFolder", "folder", "localFolder"):
                    folder = res.get(key)
                    if isinstance(folder, dict) and folder.get("folderUri"):
                        ws_paths.append(_file_uri_to_path(str(folder["folderUri"])))
                if res.get("folderUri"):
                    ws_paths.append(_file_uri_to_path(str(res["folderUri"])))
            ws_paths = list(dict.fromkeys(p for p in ws_paths if p))

            envs: list[dict[str, Any]] = []
            for env in ((data.get("environments") or {}).get("environments")) or []:
                if not isinstance(env, dict):
                    continue
                env_paths: list[str] = []
                for er in ((env.get("resources") or {}).get("resources")) or []:
                    if isinstance(er, dict) and er.get("folderUri"):
                        env_paths.append(_file_uri_to_path(str(er["folderUri"])))
                envs.append(
                    {
                        "id": env.get("id", ""),
                        "name": env.get("name", ""),
                        "paths": env_paths,
                    }
                )
            projects.append(
                {
                    "project_id": pid,
                    "name": name,
                    "workspace_paths": ws_paths,
                    "environments": envs,
                }
            )
        projects.sort(key=lambda x: (x["name"].lower(), x["project_id"]))
        return projects

    def _project_map(self) -> dict[str, dict[str, Any]]:
        return {p["project_id"]: p for p in self.list_projects()}

    def resolve_project_id(self, project: str | None) -> str | None:
        if not project:
            return None
        needle = project.strip()
        if not needle:
            return None
        projects = self.list_projects()
        # 1. Exact ID match
        for p in projects:
            if p["project_id"] == needle:
                return p["project_id"]
        expanded = os.path.expanduser(needle)
        needle_l = expanded.lower().rstrip("/")
        # 2. Exact name or exact workspace path match
        for p in projects:
            if p["name"].lower() == needle_l:
                return p["project_id"]
            for wp in p["workspace_paths"]:
                wp_norm = wp.lower().rstrip("/")
                if wp_norm == needle_l or Path(wp).name.lower() == needle_l:
                    return p["project_id"]
        # 3. Longest workspace directory prefix match
        if "/" in expanded:
            try:
                norm_path = os.path.normpath(expanded).lower()
            except Exception:
                norm_path = needle_l
            best_pid: str | None = None
            best_len = -1
            for p in projects:
                for wp in p["workspace_paths"]:
                    wp_norm = os.path.normpath(wp).lower()
                    if norm_path == wp_norm or norm_path.startswith(wp_norm + "/"):
                        if len(wp_norm) > best_len:
                            best_len = len(wp_norm)
                            best_pid = p["project_id"]
            if best_pid is not None:
                return best_pid
        # 4. Unique substring match on name or workspace path
        matches = [
            p
            for p in projects
            if needle_l in p["name"].lower()
            or any(needle_l in wp.lower() for wp in p["workspace_paths"])
        ]
        if len(matches) == 1:
            return matches[0]["project_id"]
        if len(matches) > 1:
            names = ", ".join(f"{m['name']} ({m['project_id']})" for m in matches[:8])
            raise ValueError(f"Ambiguous project '{project}'. Matching projects: {names}")
        if re.fullmatch(r"[0-9a-fA-F-]{36}|outside-of-project|default-cli-project", needle):
            return needle
        avail = ", ".join(p["name"] for p in projects if p["workspace_paths"]) or ", ".join(
            p["name"] for p in projects[:10]
        )
        raise ValueError(
            f"Unknown project '{project}'. Available workspace projects: {avail}. "
            "Use antigravity_list_projects to inspect all configured projects."
        )

    # ------------------------------------------------------------------
    # Conversation formatting & enrichment
    # ------------------------------------------------------------------

    def _format_conversation(
        self, conv: dict[str, Any], proj_map: dict[str, dict[str, Any]], now_ts: float
    ) -> dict[str, Any]:
        cid = str(conv.get("id") or "")
        meta = conv.get("metadata") or {}
        ann = conv.get("annotations") or {}
        state = conv.get("state") or {}

        raw_state = str(state.get("runState") or "RUN_STATE_UNSPECIFIED")
        run_state = RUN_STATE_MAP.get(raw_state, raw_state.lower())
        is_running = raw_state in ACTIVE_RUN_STATES

        project_id = str(meta.get("projectId") or "")
        proj = proj_map.get(project_id)
        project_name = proj["name"] if proj else ""
        workspace_paths = list(proj["workspace_paths"]) if proj else []

        title = str(ann.get("title") or "").strip()
        summary = str(state.get("summary") or "").strip()
        display_title = title or summary or cid

        update_time = str(state.get("updateTime") or "")
        create_time = str(meta.get("createTime") or "")
        upd_epoch = _parse_rfc3339(update_time)
        age_seconds = round(max(0.0, now_ts - upd_epoch), 1) if upd_epoch is not None else None

        meta_tags = [str(t) for t in (meta.get("tags") or [])]
        user_tags = [str(t) for t in (ann.get("tags") or [])]
        all_tags = list(dict.fromkeys(meta_tags + user_tags))

        return {
            "conversation_id": cid,
            "title": display_title,
            "custom_title": title,
            "summary": summary,
            "run_state": run_state,
            "raw_run_state": raw_state,
            "is_running": is_running,
            "project_id": project_id,
            "project_name": project_name,
            "workspace_paths": workspace_paths,
            "environment_id": str(meta.get("environmentId") or ""),
            "parent_conversation_id": str(meta.get("parentConversationId") or ""),
            "root_conversation_id": str(meta.get("rootConversationId") or ""),
            "create_time": create_time,
            "update_time": update_time,
            "age_seconds": age_seconds,
            "tags": all_tags,
            "pinned": bool(ann.get("pinned", False)),
            "starred": bool(ann.get("starred", False)),
            "archived": bool(ann.get("archived", False)),
        }

    # ------------------------------------------------------------------
    # Public operations exposed by the daemon
    # ------------------------------------------------------------------

    def list_sessions(
        self,
        *,
        only_running: bool = False,
        project: str | None = None,
        query: str | None = None,
        include_archived: bool = False,
        parent_conversation_id: str | None = None,
        tags: list[str] | None = None,
        limit: int | None = None,
        sort_running_first: bool = True,
        scan_max_pages: int = 5,
    ) -> dict[str, Any]:
        eff_limit = self.config.default_list_limit if limit is None else int(limit)
        eff_limit = max(1, min(eff_limit, 100))
        proj_map = self._project_map()
        now_ts = time.time()

        exact_project_id: str | None = None
        project_substring: str | None = None
        if project and project.strip():
            try:
                resolved = self.resolve_project_id(project)
                if resolved in proj_map:
                    exact_project_id = resolved
                else:
                    project_substring = project.strip().lower()
            except ValueError:
                project_substring = project.strip().lower()

        base_req: dict[str, Any] = {
            "pageSize": 100,
            "includeArchived": bool(include_archived),
        }
        if exact_project_id:
            base_req["projectId"] = exact_project_id
        if parent_conversation_id is not None:
            base_req["parentConversationId"] = parent_conversation_id
        if tags:
            base_req["tags"] = [str(t) for t in tags if str(t).strip()]

        all_formatted: list[dict[str, Any]] = []
        page_token = ""
        pages_fetched = 0
        has_more = False

        max_pages = max(1, min(scan_max_pages, 10))
        if not (only_running or query or project_substring):
            max_pages = 1

        while pages_fetched < max_pages:
            req = dict(base_req)
            if page_token:
                req["pageToken"] = page_token
            data = self._call_conversation_service("ListConversations", req)
            raw_list = data.get("conversations") or []
            for conv in raw_list:
                all_formatted.append(self._format_conversation(conv, proj_map, now_ts))
            pages_fetched += 1
            page_token = str(data.get("nextPageToken") or "")
            has_more = bool(page_token)
            if not page_token:
                break

        running_total = sum(1 for c in all_formatted if c["is_running"])

        filtered = all_formatted
        if project_substring:
            filtered = [
                c
                for c in filtered
                if project_substring in c["project_id"].lower()
                or project_substring in c["project_name"].lower()
                or any(project_substring in wp.lower() for wp in c["workspace_paths"])
            ]

        if query and query.strip():
            q = query.strip().lower()
            filtered = [
                c
                for c in filtered
                if q in c["conversation_id"].lower()
                or q in c["title"].lower()
                or q in c["summary"].lower()
                or q in c["project_name"].lower()
                or any(q in wp.lower() for wp in c["workspace_paths"])
                or any(q in t.lower() for t in c["tags"])
            ]

        if only_running:
            filtered = [c for c in filtered if c["is_running"]]

        if sort_running_first:
            filtered.sort(
                key=lambda c: (
                    0 if c["raw_run_state"] == "RUN_STATE_RUNNING" else (1 if c["is_running"] else 2),
                    -(_parse_rfc3339(c["update_time"]) or 0.0),
                )
            )

        sessions = filtered[:eff_limit]
        return {
            "ok": True,
            "total_scanned": len(all_formatted),
            "running_count": running_total,
            "matched_count": len(filtered),
            "returned_count": len(sessions),
            "has_more_pages": has_more,
            "sessions": sessions,
        }

    def get_session(
        self,
        conversation_id: str,
        *,
        include_recent_messages: bool = False,
        recent_limit: int = 6,
    ) -> dict[str, Any]:
        cid = conversation_id.strip()
        if not cid:
            raise ValueError("conversation_id is required")

        proj_map = self._project_map()
        now_ts = time.time()
        raw = self._call_conversation_service("GetConversation", {"conversationId": cid})
        conv_obj = raw.get("conversation") if isinstance(raw.get("conversation"), dict) else raw
        session = self._format_conversation(conv_obj, proj_map, now_ts)

        try:
            rc, out, _ = self._run_agentapi(["get-conversation-metadata", cid], timeout=10.0)
            if rc == 0 and out:
                meta_resp = json.loads(out)
                inner = (
                    ((meta_resp.get("response") or {}).get("conversationMetadata") or {}).get("metadata")
                    or {}
                )
                workspaces = []
                for ws in inner.get("workspaces") or []:
                    if not isinstance(ws, dict):
                        continue
                    repo = ws.get("repository") or {}
                    workspaces.append(
                        {
                            "path": _file_uri_to_path(str(ws.get("workspaceFolderAbsoluteUri") or "")),
                            "git_root": _file_uri_to_path(str(ws.get("gitRootAbsoluteUri") or "")),
                            "branch": str(ws.get("branchName") or ""),
                            "repo": str(repo.get("computedName") or ""),
                        }
                    )
                if workspaces:
                    session["workspaces"] = workspaces
                    if not session["workspace_paths"]:
                        session["workspace_paths"] = [w["path"] for w in workspaces if w["path"]]
                if inner.get("interactionMode"):
                    session["interaction_mode"] = inner["interactionMode"]
        except Exception:
            pass

        result: dict[str, Any] = {"ok": True, "session": session}
        if include_recent_messages:
            result["recent_messages"] = self.read_recent_messages(
                cid, limit=recent_limit, max_chars_per_message=1500
            ).get("messages", [])
        return result

    def read_recent_messages(
        self,
        conversation_id: str,
        *,
        limit: int = 10,
        max_chars_per_message: int | None = None,
        include_tool_calls: bool = False,
        include_thinking: bool = False,
    ) -> dict[str, Any]:
        cid = conversation_id.strip()
        if not cid or "/" in cid or "\\" in cid or ".." in cid:
            raise ValueError("Invalid conversation_id")

        limit = max(1, min(int(limit), 50))
        eff_max_chars = (
            self.config.default_max_chars_per_message
            if max_chars_per_message is None
            else int(max_chars_per_message)
        )
        max_chars = max(100, min(eff_max_chars, 20000))
        transcript_path = self.config.brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
        if not transcript_path.is_file():
            return {
                "ok": True,
                "conversation_id": cid,
                "transcript_exists": False,
                "messages": [],
            }

        messages: list[dict[str, Any]] = []
        with transcript_path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                etype = entry.get("type")
                if etype == "USER_INPUT":
                    text = _clean_user_prompt(str(entry.get("content") or ""))
                    if not text:
                        continue
                    messages.append(
                        {
                            "step_index": entry.get("step_index"),
                            "role": "user",
                            "source": entry.get("source"),
                            "created_at": entry.get("created_at"),
                            "text": _truncate(text, max_chars),
                        }
                    )
                elif etype == "PLANNER_RESPONSE":
                    text = str(entry.get("content") or "").strip()
                    thinking = str(entry.get("thinking") or "").strip() if include_thinking else ""
                    tool_calls = entry.get("tool_calls") if include_tool_calls else None
                    if not text and not thinking and not tool_calls:
                        continue
                    item: dict[str, Any] = {
                        "step_index": entry.get("step_index"),
                        "role": "assistant",
                        "model": entry.get("model"),
                        "created_at": entry.get("created_at"),
                    }
                    if text:
                        item["text"] = _truncate(text, max_chars)
                    if thinking:
                        item["thinking"] = _truncate(thinking, min(max_chars, 1000))
                    if tool_calls:
                        item["tool_calls"] = [
                            tc.get("name") if isinstance(tc, dict) else str(tc)
                            for tc in tool_calls
                        ]
                    messages.append(item)

        recent = messages[-limit:]
        return {
            "ok": True,
            "conversation_id": cid,
            "transcript_exists": True,
            "total_messages": len(messages),
            "returned_count": len(recent),
            "messages": recent,
        }

    def send_message(
        self,
        conversation_id: str,
        message: str,
        *,
        sender: str | None = None,
        title: str | None = None,
        as_user: bool = False,
        model: str | None = None,
    ) -> dict[str, Any]:
        cid = conversation_id.strip()
        if not cid:
            raise ValueError("conversation_id is required")
        content = message.strip()
        if not content:
            raise ValueError("message must be non-empty")

        sender_clean = (sender if sender is not None else (self.config.default_sender or "")).strip()
        title_clean = (title or "").strip()

        args = ["send-message"]
        if sender_clean and not content.startswith((f"[From {sender_clean}]", f"[{sender_clean}]")):
            content = f"[From {sender_clean}]\n{content}"
        if as_user:
            args.append("--as-user")
            if model and model.strip():
                args.append(f"--model={model.strip()}")
        else:
            effective_title = title_clean or (f"Message from {sender_clean}" if sender_clean else "External message")
            args.append(f"--title={effective_title}")

        args.extend([cid, content])
        rc, out, err = self._run_agentapi(args)
        if rc != 0:
            raise RuntimeError(
                f"agentapi send-message failed (exit {rc}): {err or out or 'unknown error'}"
            )

        updated_state: dict[str, Any] | None = None
        try:
            updated_state = self.get_session(cid).get("session")
        except Exception:
            pass

        return {
            "ok": True,
            "conversation_id": cid,
            "mode": "user_prompt" if as_user else "agent_notification",
            "sender": sender_clean or None,
            "stdout": out,
            "session": updated_state,
        }

    def start_session(
        self,
        *,
        prompt: str | None = None,
        project: str | None = None,
        environment_id: str | None = None,
        title: str | None = None,
        model: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        req: dict[str, Any] = {}
        resolved_project = self.resolve_project_id(project) if project else None
        if resolved_project:
            req["projectId"] = resolved_project
        if environment_id and environment_id.strip():
            if not resolved_project:
                raise ValueError("project is required when environment_id is set")
            req["environmentId"] = environment_id.strip()
        if title and title.strip():
            req["title"] = title.strip()
        if model and model.strip():
            req["model"] = model.strip()
        if tags:
            req["tags"] = [str(t) for t in tags if str(t).strip()]
        if prompt and prompt.strip():
            req["prompt"] = [{"text": prompt.strip()}]

        raw = self._call_conversation_service("CreateConversation", req, timeout=self.config.send_timeout_s)
        conv_obj = raw.get("conversation") if isinstance(raw.get("conversation"), dict) else raw
        proj_map = self._project_map()
        session = self._format_conversation(conv_obj, proj_map, time.time())
        return {
            "ok": True,
            "conversation_id": session["conversation_id"],
            "session": session,
        }

    def update_session(
        self,
        conversation_id: str,
        *,
        title: str | None = None,
        archived: bool | None = None,
        pinned: bool | None = None,
        starred: bool | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        cid = conversation_id.strip()
        if not cid:
            raise ValueError("conversation_id is required")
        annotations: dict[str, Any] = {}
        if title is not None:
            annotations["title"] = title
        if archived is not None:
            annotations["archived"] = bool(archived)
        if pinned is not None:
            annotations["pinned"] = bool(pinned)
        if starred is not None:
            annotations["starred"] = bool(starred)
        if tags is not None:
            annotations["tags"] = [str(t) for t in tags if str(t).strip()]
        if not annotations:
            raise ValueError("At least one field (title, archived, pinned, starred, tags) must be provided")
        raw = self._call_conversation_service(
            "UpdateConversation",
            {"conversationId": cid, "annotations": annotations},
            timeout=15.0,
        )
        conv_obj = raw.get("conversation") if isinstance(raw.get("conversation"), dict) else raw
        proj_map = self._project_map()
        session = self._format_conversation(conv_obj, proj_map, time.time())
        return {"ok": True, "conversation_id": cid, "session": session}

    def health(self) -> dict[str, Any]:
        env_keys = sorted(
            k for k in os.environ.keys() if k.startswith(("ANTIGRAVITY_", "AGY_"))
        )
        info: dict[str, Any] = {
            "ok": False,
            "status": "degraded",
            "sidecar_running": True,
            "bridge_reachable": True,
            "pid": os.getpid(),
            "ls_version": self.ls_version or None,
            "has_ls_address": bool(self.ls_address),
            "has_csrf_token": bool(self.csrf_token),
            "agentapi_available": bool(self.agentapi_bin),
            "messaging_ready": bool(self.agentapi_bin),
            "agentapi_bin": self.agentapi_bin or None,
            "project_count": len(self.list_projects()),
            "antigravity_env_keys": env_keys,
        }
        if self.has_conversation_service():
            try:
                res = self.list_sessions(limit=25, scan_max_pages=2)
                info["conversation_service_reachable"] = True
                info["running_sessions_count"] = res["running_count"]
                info["recent_sessions_scanned"] = res["total_scanned"]
                info["ok"] = True
                info["status"] = "ready"
            except Exception as exc:
                info["conversation_service_reachable"] = False
                info["conversation_service_error"] = str(exc)
                info["next_action"] = (
                    "Restart the Antigravity desktop app so the sidecar receives a fresh ConversationService endpoint."
                )
        else:
            info["conversation_service_reachable"] = False
            info["next_action"] = (
                "Launch the sidecar through Antigravity (not standalone) so ANTIGRAVITY_LS_ADDRESS and "
                "ANTIGRAVITY_CSRF_TOKEN are injected automatically."
            )
        return info
