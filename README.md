# donts

Claude Code에게 "앞으로 이러지 마"라고 한 말을 **금지 규칙 목록**으로 관리하는 스킬입니다.

규칙마다 번호, 날짜, 이유, 대안을 남기고, 전역·팀·개인 범위로 나눠 저장합니다. 필요하면 Claude Code의 권한 설정(확인창/차단)과도 연결합니다.

> **English:** `donts` is a Claude Code skill that keeps your "don't do this" rules in one managed list. Rules have IDs, dates, reasons and alternatives, live in global / team / personal scopes, and can be linked to `ask` / `deny` permissions. The skill's instructions and output are in Korean.

## 이런 식으로 씁니다

```
나:     앞으로 npm 쓰지 마. pnpm 써.
Claude: [G1] `npm` 사용 금지 | 대신: `pnpm`
```

이후 "패키지 설치해"라고 하면 `pnpm`으로 설치합니다. "npm으로 설치해"처럼 규칙과 정면으로 부딪히는 지시를 하면, 규칙을 보여주고 이번만 허용할지, 규칙을 바꿀지, 취소할지 묻습니다.

## 설치

필요한 것: Claude Code, Python 3 (점검 기능), git (프로젝트별 목록)

```bash
git clone https://github.com/leenuu/donts.git
cd donts
./install.sh
```

Claude Code를 새로 시작하면 적용됩니다. 설치되는 파일은 다음과 같습니다.

| 위치 | 내용 |
|---|---|
| `~/.claude/skills/donts/` | 스킬 본체와 점검 스크립트 |
| `~/.claude/rules/donts-policy.md` | 규칙을 기록하고 지키는 기준 |
| `~/.claude/rules/donts.md` | 내 전역 금지 목록 (없을 때만 빈 파일로 생성) |

**업데이트:** `git pull` 후 `./install.sh`를 다시 실행합니다. 금지 목록은 건드리지 않고, 내용이 달라진 파일은 `~/.claude/donts-backup/`에 백업한 뒤 바꿉니다.

## 사용법

명령어 대신 평소 말로 해도 됩니다.

| 명령 | 하는 일 | 말로 할 때 |
|---|---|---|
| `/donts list` | 금지 목록 보기 | "금지 목록 보여줘" |
| `/donts add` | 규칙 추가. 겹치거나 충돌하는 규칙을 먼저 찾음 | "앞으로 `any` 타입 쓰지 마" |
| `/donts remove G3` | 확인 후 삭제 | "G3 규칙 삭제해" |
| `/donts move G3 P` | 다른 범위로 이동 | "G3을 이 프로젝트로 옮겨" |
| `/donts init` | 현재 프로젝트에 목록 만들기 | "이 프로젝트에 금지 목록 만들어" |
| `/donts clean` | 중복·모호한 규칙 정리안 제시 | "금지 규칙 정리해줘" |
| `/donts doctor` | 설치·형식·충돌 점검 (읽기 전용) | "돈츠 점검해줘" |
| `/donts doctor full` | 위 점검 + prompt-audit | "돈츠 전체 점검해줘" |

"지금은 커밋하지 마"처럼 이번 작업에만 해당하는 말은 저장하지 않고 따르기만 합니다.

## 범위

| 범위 | 파일 | 용도 |
|---|---|---|
| **G** 전역 | `~/.claude/rules/donts.md` | 모든 프로젝트에 적용 |
| **P** 프로젝트 공유 | `.claude/rules/donts.md` | 팀과 공유 (git에 커밋) |
| **L** 프로젝트 개인 | `.claude/rules/donts.local.md` | 나만 적용 (`.gitignore`에 등록) |

## 규칙 형식

```markdown
- [G3] 2026-10-08 | `git push --force` 금지 | 이유: 원격 기록이 사라짐 | 대신: `git push --force-with-lease` | 강제: `ask Bash(git push --force *)`
```

`이유`, `대신`, `강제`는 선택입니다. `강제`는 명령이나 파일에 대한 금지를 추가할 때 Claude가 제안하며, 승인하면 해당 범위의 settings 파일에도 권한 규칙을 넣습니다.

- `ask`: 실행할 때마다 확인창을 띄웁니다.
- `deny`: 실행을 막습니다.

## 알아둘 점

- **완전한 차단 장치가 아닙니다.** `강제`가 없는 규칙은 Claude가 지침으로 읽고 따르는 것입니다. `강제`를 걸어도 명령을 다른 형태로 쓰면 빠져나갈 수 있습니다.
- 금지 목록은 매 세션 로드되므로 길수록 컨텍스트를 씁니다. 합쳐서 50개를 넘으면 정리를 제안합니다.
- `/doctor prompt-audit` 연동은 Claude Code 2.1.283 이상이 필요합니다.
- macOS에서 만들어 쓰고 있습니다. Windows는 확인하지 않았습니다.

## 삭제

```bash
rm -r ~/.claude/skills/donts ~/.claude/rules/donts-policy.md
```

금지 목록까지 지우려면 `~/.claude/rules/donts.md`도 삭제하세요. 지우지 않으면 규칙은 계속 적용됩니다. `강제`로 추가한 권한 규칙은 settings 파일에 남으므로 직접 지워야 합니다.

## 라이선스

[MIT](LICENSE)
