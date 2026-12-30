#!/usr/bin/env python3
"""donts doctor: 기계적으로 확인할 수 있는 항목만 점검한다. 읽기 전용이다.

사용: python3 doctor.py [--cwd 폴더]
--home 과 --skip-cli 는 테스트용이다.

충돌·모호함처럼 판단이 필요한 항목은 점검하지 않고, 판단에 쓸 자료만 출력한다.
한 점검이 실패해도 나머지 점검은 계속한다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

MOVE_NOTE = "옮기지 말 것"
HEADER_SENTENCE = "이 목록의 항목은 모든 작업에서 반드시 지킬 것"
ITEM_HEAD = re.compile(r"^- \[([A-Z]+)(\d+)\] (\d{4}-\d{2}-\d{2}) \|(.*)$")
NEXT_ID = re.compile(r"<!--\s*next-id:\s*(\d+)\s*-->")
EXCEPTION_REF = re.compile(r"\(([GPL])(\d+) 예외\)")
ENFORCE_ENTRY = re.compile(r"^(ask|deny)\s+(\S.*)$")
BACKTICK = re.compile(r"`([^`]+)`")
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")
PROHIBIT_HINT = re.compile(
    r"금지|하지\s*마|하지\s*말|쓰지\s*마|쓰지\s*말|절대|다시는|never|don'?t|do not|must not|avoid",
    re.IGNORECASE)

PROMPT_AUDIT_MIN = (2, 1, 283)  # 공식 문서: /doctor prompt-audit 최소 버전
MAX_ITEMS = 50
MAX_LINES = 200
LISTING_LIMIT = 1536  # description + when_to_use가 스킬 목록에서 잘리는 길이
CATEGORIES = ("설치", "형식", "강제 장치")
SYMBOL = {"problem": "❌", "warn": "⚠️", "info": "ⓘ"}
LIST_PATHS = {"P": ".claude/rules/donts.md", "L": ".claude/rules/donts.local.md"}
DONTS_FILES = {"donts.md", "donts.local.md", "donts-policy.md"}


# --- 공통 도우미 ---

class Report:
    def __init__(self):
        self.rows = []  # (범주, 수준, 위치, 내용, 제안)

    def add(self, category, level, message, where="", fix=""):
        self.rows.append((category, level, where, message, fix))

    def count(self, level):
        return sum(1 for row in self.rows if row[1] == level)

    def findings(self):
        return sum(1 for row in self.rows if row[1] in ("problem", "warn"))


class Context:
    def __init__(self, home, cwd, skip_cli):
        self.home = home
        self.claude = home / ".claude"
        self.cwd = cwd
        self.skip_cli = skip_cli
        self.root = None
        self.no_project_reason = ""
        self.policy = None
        self.lists = {}     # 범위 -> ListFile
        self.settings = {}  # 범위 -> (경로, 데이터 또는 None, 오류 또는 None)

    def show(self, path):
        try:
            return "~/" + str(Path(path).relative_to(self.home))
        except ValueError:
            return str(path)

    def loaded_lists(self):
        return [self.lists[s] for s in ("G", "P", "L") if s in self.lists and self.lists[s].exists]


def run(cmd, timeout=60):
    """명령을 실행한다. 실패해도 예외 없이 (None, 사유)를 돌려준다."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return None, f"`{cmd[0]}` 명령을 찾을 수 없음"
    except subprocess.TimeoutExpired:
        return None, f"`{cmd[0]}` 시간 초과"
    except OSError as exc:
        return None, str(exc)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def git(root, *args):
    return run(["git", "-C", str(root), *args])


def is_within(path, parent):
    return path == parent or parent in path.parents


def first_lines(text, limit=2):
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return " / ".join(lines[:limit])[:240]


# --- 파일 읽기 ---

def split_fields(rest):
    """`|`로 필드를 나눈다. 백틱 안의 `|`는 나누지 않는다."""
    parts, buf, in_tick = [], [], False
    for ch in rest:
        if ch == "`":
            in_tick = not in_tick
        if ch == "|" and not in_tick:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf).strip())
    return parts


class Item:
    def __init__(self, lineno, prefix, digits, day, rest, raw):
        self.lineno = lineno
        self.prefix = prefix
        self.number = int(digits)
        self.id = f"{prefix}{self.number}"
        self.day = day
        self.raw = raw
        fields = split_fields(rest)
        self.rule = fields[0]
        self.enforce = next((f for f in fields[1:] if f.startswith("강제:")), None)


class ListFile:
    """목록 파일(G/P/L) 또는 정책 파일 하나."""

    def __init__(self, scope, path):
        self.scope = scope
        self.path = path
        self.exists = path.is_file()
        self.read_error = None
        self.lines = []
        self.items = []
        self.bad_heads = []
        self.next_id = None
        self.has_note = False
        self.has_sentence = False
        self.has_paths = False
        if self.exists:
            try:
                self.lines = path.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError) as exc:
                self.read_error = str(exc)
            else:
                self._parse()

    def _parse(self):
        body_start = 0
        if self.lines and self.lines[0].strip() == "---":
            for index in range(1, len(self.lines)):
                if self.lines[index].strip() == "---":
                    body_start = index + 1
                    break
                if re.match(r"^paths\s*:", self.lines[index]):
                    self.has_paths = True
        for lineno, line in enumerate(self.lines, 1):
            if lineno <= body_start:
                continue
            if "<!--" in line and "donts:" in line and MOVE_NOTE in line:
                self.has_note = True
            found = NEXT_ID.search(line)
            if found and self.next_id is None:
                self.next_id = int(found.group(1))
            if line.strip().rstrip(".") == HEADER_SENTENCE:
                self.has_sentence = True
            if line.startswith("- "):
                head = ITEM_HEAD.match(line)
                if head:
                    self.items.append(Item(lineno, *head.groups(), line))
                else:
                    self.bad_heads.append((lineno, line))


def load_settings(path):
    if not path.is_file():
        return path, None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return path, None, str(exc)
    if not isinstance(data, dict):
        return path, None, "최상위가 객체가 아님"
    return path, data, None


def perm_rules(data, kind):
    perms = data.get("permissions") if isinstance(data, dict) else None
    rules = perms.get(kind) if isinstance(perms, dict) else None
    return [rule for rule in rules if isinstance(rule, str)] if isinstance(rules, list) else []


def unquote(value):
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def parse_frontmatter(text):
    """SKILL.md frontmatter의 간이 파서. 한 줄 값, 블록 값(> |), 목록만 다룬다."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("첫 줄이 `---`가 아님")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError("frontmatter를 닫는 `---` 줄이 없음")
    data, key, mode = {}, None, None
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        top = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if top and not line[0].isspace():
            key, value = top.group(1), top.group(2).strip()
            if value in (">", ">-", ">+", "|", "|-", "|+"):
                data[key], mode = "", "block"
            elif value == "":
                data[key], mode = [], "list"
            else:
                data[key], mode = unquote(value), "plain"
        elif key is not None and line[0].isspace():
            part = line.strip()
            if mode == "list" and part.startswith("- "):
                data[key].append(unquote(part[2:].strip()))
            elif mode in ("block", "plain"):
                data[key] = (data[key] + " " + part).strip()
            else:
                raise ValueError(f"해석할 수 없는 줄: {line.strip()[:60]}")
        else:
            raise ValueError(f"해석할 수 없는 줄: {line.strip()[:60]}")
    return data


def text_of(value):
    return value if isinstance(value, str) else ""


def detect_project(ctx):
    """프로젝트 루트 = git 저장소 루트. 홈·~/.claude와 겹치면 프로젝트 없음."""
    if ctx.cwd == ctx.home or is_within(ctx.cwd, ctx.claude):
        return None, "현재 위치가 홈 또는 ~/.claude 안"
    code, out = git(ctx.cwd, "rev-parse", "--show-toplevel")
    if code is None:
        return None, out
    if code != 0 or not out.strip():
        return None, "git 저장소가 아님"
    root = Path(out.strip().splitlines()[0]).resolve()
    if root == ctx.home or is_within(root, ctx.claude):
        return None, "저장소 루트가 홈 또는 ~/.claude 안"
    return root, ""


def load_state(ctx):
    ctx.root, ctx.no_project_reason = detect_project(ctx)
    ctx.policy = ListFile("policy", ctx.claude / "rules" / "donts-policy.md")
    ctx.lists["G"] = ListFile("G", ctx.claude / "rules" / "donts.md")
    ctx.settings["G"] = load_settings(ctx.claude / "settings.json")
    if ctx.root:
        for scope, rel in LIST_PATHS.items():
            ctx.lists[scope] = ListFile(scope, ctx.root / rel)
        ctx.settings["P"] = load_settings(ctx.root / ".claude" / "settings.json")
        ctx.settings["L"] = load_settings(ctx.root / ".claude" / "settings.local.json")


# --- [설치] ---

def check_version(ctx, rep):
    if ctx.skip_cli:
        rep.add("설치", "info", "Claude Code 버전 확인 건너뜀 (--skip-cli)")
        return
    code, out = run(["claude", "--version"], timeout=30)
    found = VERSION.search(out or "")
    if code != 0 or not found:
        rep.add("설치", "info", f"Claude Code 버전을 확인하지 못함: {first_lines(out)}")
        return
    version = tuple(int(part) for part in found.groups())
    label = ".".join(str(part) for part in version)
    if version >= PROMPT_AUDIT_MIN:
        rep.add("설치", "ok", f"Claude Code {label} (rules·auto memory·prompt-audit 지원)")
    else:
        rep.add("설치", "warn",
                f"Claude Code {label}: prompt-audit은 2.1.283 이상에서 지원. "
                "rules 폴더와 auto memory 지원 여부는 이 버전에서 확인되지 않음",
                fix="Claude Code를 업데이트할 것")


def check_required_files(ctx, rep):
    required = [ctx.claude / "rules" / "donts-policy.md", ctx.claude / "rules" / "donts.md",
                ctx.claude / "skills" / "donts" / "SKILL.md",
                ctx.claude / "skills" / "donts" / "doctor.md"]
    missing = [path for path in required if not path.is_file()]
    for path in missing:
        rep.add("설치", "problem", "필수 파일 없음", where=ctx.show(path),
                fix="파일을 다시 만들 것")
    if not missing:
        rep.add("설치", "ok", "필수 파일 4개")


def check_skill(ctx, rep):
    path = ctx.claude / "skills" / "donts" / "SKILL.md"
    if not path.is_file():
        return
    where = ctx.show(path)
    try:
        meta = parse_frontmatter(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        rep.add("설치", "problem", f"SKILL.md frontmatter를 해석하지 못함: {exc}", where=where,
                fix="frontmatter를 `---` 줄 사이의 `키: 값` 형식으로 고칠 것")
        return
    before = rep.findings()
    if text_of(meta.get("disable-model-invocation")).lower() in ("true", "yes", "on"):
        rep.add("설치", "problem", "자동 발동이 막혀 있음 (disable-model-invocation: true)",
                where=where, fix="해당 줄을 지울 것")
    if text_of(meta.get("user-invocable")).lower() in ("false", "no", "off"):
        rep.add("설치", "problem", "`/donts` 직접 호출이 막혀 있음 (user-invocable: false)",
                where=where, fix="해당 줄을 지울 것")
    if meta.get("paths"):
        rep.add("설치", "warn", "paths 설정 때문에 일부 파일을 다룰 때만 발동함", where=where,
                fix="paths 줄을 지울 것")
    if text_of(meta.get("name")) not in ("", "donts"):
        rep.add("설치", "warn", f"name이 donts가 아님 ({meta.get('name')})", where=where,
                fix="name을 donts로 고칠 것")
    description, when = text_of(meta.get("description")), text_of(meta.get("when_to_use"))
    total = len(description) + len(when) + (1 if description and when else 0)
    if not description:
        rep.add("설치", "problem", "description 없음 — 자동 발동 기준이 없음", where=where,
                fix="description을 넣을 것")
    if total > LISTING_LIMIT:
        rep.add("설치", "warn",
                f"description + when_to_use가 1,536자 초과 ({total:,}자) — 뒤쪽이 잘림",
                where=where, fix="핵심 용도를 앞에 두고 줄일 것")
    for scope, (settings_path, data, _error) in ctx.settings.items():
        overrides = data.get("skillOverrides") if isinstance(data, dict) else None
        if isinstance(overrides, dict) and "donts" in overrides and overrides["donts"] != "on":
            rep.add("설치", "warn",
                    f"skillOverrides에 donts 설정이 있음 ({overrides['donts']!r}) — "
                    "자동 발동이 제한될 수 있음",
                    where=ctx.show(settings_path), fix="`/skills`에서 donts를 다시 켤 것")
    if rep.findings() == before:
        rep.add("설치", "ok", f"SKILL.md frontmatter (description + when_to_use {total}자, 자동 발동 가능)")


def check_plugin_validate(ctx, rep):
    if ctx.skip_cli:
        return
    target = ctx.claude / "skills"
    code, out = run(["claude", "plugin", "validate", str(target)], timeout=120)
    if code is None:
        rep.add("설치", "info", f"`claude plugin validate`를 실행하지 못함: {out}")
    elif code == 0:
        rep.add("설치", "info",
                "`claude plugin validate ~/.claude/skills` 통과 (참고용: 2.1.294에서는 "
                "개인 스킬의 frontmatter 오류를 잡지 못했음. 위 frontmatter 점검이 기준)")
    else:
        rep.add("설치", "problem", f"`claude plugin validate` 실패: {first_lines(out)}",
                where=ctx.show(target), fix="출력에 나온 오류를 고칠 것")


def check_headers(ctx, rep):
    clean = 0
    for lf in [ctx.policy, *ctx.lists.values()]:
        if not lf.exists:
            continue
        where = ctx.show(lf.path)
        before = rep.findings()
        if lf.read_error:
            rep.add("설치", "problem", f"파일을 읽지 못함: {lf.read_error}", where=where,
                    fix="파일 인코딩(UTF-8)과 권한을 확인할 것")
            continue
        if lf.has_paths:
            rep.add("설치", "problem", "paths frontmatter가 있음 — 항상 로드되지 않음",
                    where=where, fix="frontmatter의 paths를 지울 것")
        if not lf.has_note:
            rep.add("설치", "warn", f"'{MOVE_NOTE}' 주석 없음", where=where,
                    fix="맨 위에 donts 주석을 다시 넣을 것")
        if lf.scope != "policy":
            if lf.next_id is None:
                rep.add("설치", "problem", "next-id 주석 없음", where=where,
                        fix="`<!-- next-id: N -->`을 넣을 것 (N = 가장 큰 번호 + 1)")
            if not lf.has_sentence:
                rep.add("설치", "warn", "안내 문장 없음", where=where,
                        fix=f"\"{HEADER_SENTENCE}\" 줄을 넣을 것")
        if rep.findings() == before:
            clean += 1
    if clean:
        rep.add("설치", "ok", f"정책·목록 파일 머리말 {clean}개 (주석·next-id 있음, paths 없음)")


def check_project(ctx, rep):
    if ctx.root is None:
        rep.add("설치", "info", f"프로젝트 없음 — {ctx.no_project_reason}. P·L 점검은 건너뜀")
        return
    rep.add("설치", "ok", f"프로젝트 판정 {ctx.root}")
    shared, local = ctx.lists["P"], ctx.lists["L"]
    if not shared.exists and not local.exists:
        rep.add("설치", "info", "이 프로젝트에는 donts 목록이 없음 (만들려면 `/donts init`)")
        return
    if shared.exists:
        where = ctx.show(shared.path)
        code, out = git(ctx.root, "ls-files", "--error-unmatch", "--", LIST_PATHS["P"])
        if code is None:
            rep.add("설치", "info", f"P 목록의 git 추적 여부를 확인하지 못함: {out}")
        elif code == 0:
            rep.add("설치", "ok", "P 목록이 git에 추적됨")
        elif git(ctx.root, "check-ignore", "-q", "--", LIST_PATHS["P"])[0] == 0:
            rep.add("설치", "problem", "P 목록이 git에서 무시됨 — 팀과 공유되지 않음", where=where,
                    fix="`.gitignore`에서 이 파일을 빼고 따로 커밋할 것")
        else:
            rep.add("설치", "warn", "P 목록이 git에 추적되지 않음 — 아직 팀과 공유되지 않음",
                    where=where, fix="이 파일만 따로 커밋할 것")
    else:
        rep.add("설치", "info", "P 목록 없음 (필요할 때 생성)")
    where = ctx.show(local.path)
    code, out = git(ctx.root, "check-ignore", "-q", "--", LIST_PATHS["L"])
    if code == 0:
        rep.add("설치", "ok", "L 목록이 git에서 무시됨")
    elif code == 1 and local.exists:
        rep.add("설치", "problem", "L 목록이 git에서 무시되지 않음 — 개인 규칙이 커밋될 수 있음",
                where=where,
                fix=f"`.gitignore`에 `{LIST_PATHS['L']}`를 넣을 것 (이미 추적 중이면 `git rm --cached`)")
    elif code == 1:
        rep.add("설치", "warn", f"`{LIST_PATHS['L']}`가 `.gitignore`에 없음 — L 목록을 만들면 커밋될 수 있음",
                where=ctx.show(ctx.root / ".gitignore"), fix=f"`.gitignore`에 `{LIST_PATHS['L']}`를 넣을 것")
    else:
        rep.add("설치", "info", f"L 목록의 git 무시 여부를 확인하지 못함: {first_lines(out)}")
    if not local.exists:
        rep.add("설치", "info", "L 목록 없음 (필요할 때 생성)")


# --- [형식] ---

def check_format(ctx, rep):
    lists = ctx.loaded_lists()
    all_ids = {item.id for lf in lists for item in lf.items}
    total = sum(len(lf.items) for lf in lists)
    heads_bad = ids_bad = refs_bad = length_bad = False
    refs_ok = 0
    for lf in lists:
        where = ctx.show(lf.path)
        for lineno, _line in lf.bad_heads:
            heads_bad = True
            rep.add("형식", "problem",
                    f"형식 오류: 줄 앞부분이 `- [{lf.scope}번호] YYYY-MM-DD |` 형식이 아님",
                    where=f"{where}:{lineno}", fix="줄 앞부분을 형식에 맞게 고칠 것")
        seen = {}
        for item in lf.items:
            spot = f"{where}:{item.lineno}"
            seen.setdefault(item.id, []).append(item.lineno)
            try:
                date.fromisoformat(item.day)
            except ValueError:
                heads_bad = True
                rep.add("형식", "problem", f"형식 오류: [{item.id}] 날짜가 유효하지 않음 ({item.day})",
                        where=spot, fix="실제 날짜(YYYY-MM-DD)로 고칠 것")
            if item.prefix != lf.scope:
                ids_bad = True
                rep.add("형식", "problem", f"접두사 불일치: [{item.id}]는 {lf.scope} 목록의 ID가 아님",
                        where=spot, fix=f"`/donts move`로 옮기거나 이 목록의 새 {lf.scope} 번호를 줄 것")
            if not item.rule:
                heads_bad = True
                rep.add("형식", "warn", f"[{item.id}] 규칙 문구가 비어 있음", where=spot,
                        fix="규칙을 적거나 항목을 지울 것")
            for prefix, digits in EXCEPTION_REF.findall(item.raw):
                ref = f"{prefix}{int(digits)}"
                if ref in all_ids:
                    refs_ok += 1
                else:
                    refs_bad = True
                    rep.add("형식", "problem",
                            f"[{item.id}]의 ({ref} 예외) 예외 표기가 존재하지 않는 ID를 가리킴",
                            where=spot, fix="표기를 지우거나 올바른 ID로 고칠 것")
        for item_id, linenos in seen.items():
            if len(linenos) > 1:
                ids_bad = True
                rep.add("형식", "problem",
                        f"ID 중복: [{item_id}] (줄 {', '.join(str(n) for n in linenos)})",
                        where=where, fix="뒤 항목에 next-id 번호를 새로 줄 것")
        own = [item.number for item in lf.items if item.prefix == lf.scope]
        if lf.next_id is not None and own and lf.next_id <= max(own):
            ids_bad = True
            rep.add("형식", "problem",
                    f"next-id({lf.next_id})가 최대 ID({lf.scope}{max(own)})보다 크지 않음 — "
                    "다음 추가 때 번호가 겹침",
                    where=where, fix=f"next-id를 {max(own) + 1}로 고칠 것")
    for lf in [ctx.policy, *lists]:
        if lf.exists and len(lf.lines) > MAX_LINES:
            length_bad = True
            rep.add("형식", "warn", f"200줄 초과 ({len(lf.lines)}줄) — 길수록 덜 지켜짐",
                    where=ctx.show(lf.path), fix="`/donts clean`으로 정리할 것")
    if total > MAX_ITEMS:
        rep.add("형식", "warn", f"항목 50개 초과 (합계 {total}개)", fix="`/donts clean`으로 정리할 것")
    else:
        rep.add("형식", "ok", f"항목 수 합계 {total}개")
    if not heads_bad:
        rep.add("형식", "ok", "항목 줄 앞부분 형식")
    if not ids_bad:
        rep.add("형식", "ok", "ID 접두사·중복·next-id")
    if refs_ok and not refs_bad:
        rep.add("형식", "ok", f"예외 표기 {refs_ok}개")
    if not length_bad:
        rep.add("형식", "ok", "파일 길이 200줄 이하")


# --- [강제 장치] ---

def enforcement_entries(field):
    spans = [span.strip() for span in BACKTICK.findall(field)]
    entries = [ENFORCE_ENTRY.match(span) for span in spans]
    parsed = [(found.group(1), found.group(2).strip()) for found in entries if found]
    return parsed, (not spans or len(parsed) != len(spans))


def check_enforcement(ctx, rep):
    parsed_ok = 0
    for _scope, (path, data, error) in ctx.settings.items():
        if error:
            rep.add("강제 장치", "problem", f"JSON 파싱 실패: {error}", where=ctx.show(path),
                    fix="JSON 문법 오류를 고칠 것")
        elif data is not None:
            parsed_ok += 1
    if parsed_ok:
        rep.add("강제 장치", "ok", f"settings 파일 {parsed_ok}개 JSON 파싱")
    linked = {scope: set() for scope in ctx.settings}
    matched = 0
    for lf in ctx.loaded_lists():
        path, data, error = ctx.settings[lf.scope]
        where = ctx.show(path) + ("" if path.is_file() else " (파일 없음)")
        for item in lf.items:
            if item.enforce is None:
                continue
            entries, unclear = enforcement_entries(item.enforce)
            if unclear:
                rep.add("강제 장치", "warn", f"[{item.id}] 강제: 표기를 해석하지 못함",
                        where=f"{ctx.show(lf.path)}:{item.lineno}",
                        fix="강제: 뒤에 `ask 규칙` 또는 `deny 규칙`을 백틱으로 적을 것")
            for kind, rule in entries:
                linked[lf.scope].add(rule)
                if error:
                    rep.add("강제 장치", "info", f"[{item.id}] settings를 읽지 못해 강제 규칙을 확인하지 못함")
                    continue
                other = "deny" if kind == "ask" else "ask"
                if rule in perm_rules(data, kind):
                    matched += 1
                elif rule in perm_rules(data, other):
                    rep.add("강제 장치", "warn",
                            f"[{item.id}] `{kind} {rule}`로 기록됐지만 settings에는 {other}에 있음",
                            where=where, fix="목록의 강제: 표기와 settings 중 한쪽을 맞출 것")
                else:
                    rep.add("강제 장치", "problem",
                            f"[{item.id}] 강제 규칙이 settings에 없음: `{kind} {rule}`", where=where,
                            fix="settings에 규칙을 다시 넣거나 항목의 강제: 필드를 지울 것")
    if matched:
        rep.add("강제 장치", "ok", f"강제 규칙 {matched}개가 settings와 일치")
    any_unlinked = False
    for scope, (path, data, _error) in ctx.settings.items():
        unlinked = [f"`{kind} {rule}`" for kind in ("ask", "deny")
                    for rule in perm_rules(data, kind) if rule not in linked[scope]]
        if unlinked:
            any_unlinked = True
            rep.add("강제 장치", "info",
                    f"donts와 연결되지 않은 ask/deny 규칙 {len(unlinked)}개 ({ctx.show(path)}): "
                    + ", ".join(unlinked))
    if not any_unlinked:
        rep.add("강제 장치", "info", "donts와 연결되지 않은 ask/deny 규칙 0개")


# --- 판단 점검 자료 ---

def instruction_files(ctx):
    found = []

    def rules_in(base):
        return sorted(p for p in base.rglob("*.md") if p.name not in DONTS_FILES) \
            if base.is_dir() else []

    def skills_in(base):
        return sorted(p for p in base.glob("*/SKILL.md") if p.parent.name != "donts") \
            if base.is_dir() else []

    def add(path):
        if path.is_file():
            found.append(path)

    add(ctx.claude / "CLAUDE.md")
    found += rules_in(ctx.claude / "rules")
    found += skills_in(ctx.claude / "skills")
    if ctx.root:
        for name in ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md",
                     ".claude/CLAUDE.md", ".claude/AGENTS.md"):
            add(ctx.root / name)
        found += rules_in(ctx.root / ".claude" / "rules")
        found += skills_in(ctx.root / ".claude" / "skills")
    return found


def memory_material(ctx):
    if os.environ.get("CLAUDE_CODE_DISABLE_AUTO_MEMORY", "").lower() in ("1", "true", "yes"):
        return ["auto memory: 꺼져 있음 (환경변수) — 건너뜀"]
    enabled, directory = True, None
    for scope in ("G", "P", "L"):  # 뒤 범위가 앞 범위를 덮어쓴다
        data = ctx.settings.get(scope, (None, None, None))[1]
        if isinstance(data, dict):
            if "autoMemoryEnabled" in data:
                enabled = bool(data["autoMemoryEnabled"])
            if isinstance(data.get("autoMemoryDirectory"), str):
                directory = data["autoMemoryDirectory"]
    if not enabled:
        return ["auto memory: 꺼져 있음 (autoMemoryEnabled) — 건너뜀"]
    if directory:
        path = ctx.home / directory[2:] if directory.startswith("~/") else Path(directory)
    else:
        name = re.sub(r"[^A-Za-z0-9]", "-", str(ctx.root or ctx.cwd))
        path = ctx.claude / "projects" / name / "memory"
    if not path.is_dir():
        return [f"auto memory: 폴더 없음 ({ctx.show(path)}) — 건너뜀"]
    files = sorted(path.rglob("*.md"))
    if not files:
        return [f"auto memory: {ctx.show(path)} — 비어 있음"]
    lines = [f"auto memory: {ctx.show(path)} — 파일 {len(files)}개 (금지 관련 내용이 남았는지 읽고 판단)"]
    hints = []
    for file in files:
        lines.append(f"  {file.relative_to(path)}")
        try:
            content = file.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        hints += [f"  {file.relative_to(path)}:{n}: {line.strip()[:120]}"
                  for n, line in enumerate(content, 1) if PROHIBIT_HINT.search(line)]
    if hints:
        lines.append("금지 관련 표현이 있는 줄 (참고, 최대 20줄):")
        lines += hints[:20]
    return lines


def judgment_material(ctx):
    lists = ctx.loaded_lists()
    items = [item for lf in lists for item in lf.items]
    lines = ["[판단 점검 자료] 스크립트가 판단하지 않은 것. 직접 읽고 판단할 것",
             f"전체 항목 {len(items)}개:"]
    lines += [f"  {item.raw[2:]}" for item in items] or ["  (없음)"]
    candidates = [item.id for item in items if item.enforce is None and BACKTICK.search(item.rule)]
    lines.append("강제: 필드가 없고 명령·패턴(백틱)이 있는 항목: " + (", ".join(candidates) or "없음"))
    files = instruction_files(ctx)
    lines.append(f"충돌을 확인할 다른 지시 파일 {len(files)}개:")
    lines += [f"  {ctx.show(path)}" for path in files] or ["  (없음)"]
    return lines + memory_material(ctx)


# --- 실행 ---

CHECKS = (
    ("설치", "버전", check_version),
    ("설치", "필수 파일", check_required_files),
    ("설치", "SKILL.md", check_skill),
    ("설치", "plugin validate", check_plugin_validate),
    ("설치", "파일 머리말", check_headers),
    ("설치", "프로젝트", check_project),
    ("형식", "형식", check_format),
    ("강제 장치", "강제 장치", check_enforcement),
)


def render(ctx, rep, material):
    lines = [f"[donts doctor · 기계 점검] 문제 {rep.count('problem')} · 경고 {rep.count('warn')} · "
             f"정상 {rep.count('ok')} · 참고 {rep.count('info')}",
             f"프로젝트: {ctx.root}" if ctx.root else f"프로젝트: 없음 ({ctx.no_project_reason})",
             ""]
    for category in CATEGORIES:
        rows = [row for row in rep.rows if row[0] == category]
        if not rows:
            continue
        lines.append(f"[{category}]")
        for level in ("problem", "warn"):
            for _cat, row_level, where, message, fix in rows:
                if row_level == level:
                    lines.append(f"{SYMBOL[level]} " + (f"{where} — " if where else "") + message
                                 + (f" | 제안: {fix}" if fix else ""))
        oks = [row[3] for row in rows if row[1] == "ok"]
        if oks:
            lines.append(f"✅ 정상 {len(oks)}: " + " / ".join(oks))
        for _cat, row_level, where, message, _fix in rows:
            if row_level == "info":
                lines.append(f"{SYMBOL['info']} " + (f"{where} — " if where else "") + message)
        lines.append("")
    return "\n".join(lines + material)


def main(argv=None):
    parser = argparse.ArgumentParser(description="donts 기계 점검 (읽기 전용)")
    parser.add_argument("--cwd", default=os.getcwd(), help="점검할 작업 폴더 (기본: 현재 폴더)")
    parser.add_argument("--home", default=str(Path.home()), help=argparse.SUPPRESS)
    parser.add_argument("--skip-cli", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    ctx = Context(Path(args.home).resolve(), Path(args.cwd).resolve(), args.skip_cli)
    rep = Report()
    try:
        load_state(ctx)
    except Exception as exc:  # 상태를 못 읽어도 가능한 점검은 계속한다
        rep.add("설치", "info", f"점검 준비 실패: {type(exc).__name__}: {exc}")
        ctx.policy = ctx.policy or ListFile("policy", ctx.claude / "rules" / "donts-policy.md")
    for category, label, check in CHECKS:
        try:
            check(ctx, rep)
        except Exception as exc:  # 한 점검이 실패해도 나머지는 계속한다
            rep.add(category, "info", f"점검 실패({label}): {type(exc).__name__}: {exc}")
    try:
        material = judgment_material(ctx)
    except Exception as exc:
        material = [f"[판단 점검 자료] 만들지 못함: {type(exc).__name__}: {exc}"]
    print(render(ctx, rep, material))
    return 0


if __name__ == "__main__":
    sys.exit(main())
