# CHECKSHEET.md

## 미커밋 작업

- `tools/release.py` 추가 (`next`·`msg`·`tag`·`retag`·`release`·`check`): 태그 메시지를 HEAD 에 커밋된 CHANGELOG 에서 만들고, `tag` 는 맨 위 절·커밋 메시지 머리·HEAD 배포 서명을 확인한 뒤 닮. `tests/test_release.py`, SPEC 도구·시험 표
- Release 는 제목 `Installer (Windows, x64)`·본문 없음으로 정함 (앱 내역은 태그 메시지에). 지금 v26.11.23.01 Release 본문은 12/03 비움. `/release` 스킬도 스크립트 기준으로 고침
- 판단: `check` 는 지금 태그 12개 전부 메시지가 CHANGELOG 와 같고 문제 없음(12/03). `release` 명령은 설치 파일 빌드 때까지 실제로는 안 돌려 봄

## 시험

- 12-03 Python 139/139 · node 34/34 통과

## 아직 정할 것

- 런처 설치 파일(Release `dogani-setup.exe`)도 배포 서명 키로 서명할지. 지금은 GitHub 주소·크기·sha256 만 믿음
- 스마트 앱 컨트롤이 켜진 PC(윈도우를 새로 설치한 개인 노트북 등)는 설치 파일이 막힘. 코드 서명 인증서를 쓸지, 안내만 할지
- 방화벽 확인창을 취소한 PC 는 호스트로 남이 못 붙음. 설치 파일이 방화벽 규칙을 넣을지 (관리자 권한 필요해짐)
- 공휴일 끄기·공휴일 근무·아이 휴업일 → ROADMAP.md 근무일·휴일 지정 "정할 것"

## 직접 확인 필요

시험·`fake_pc`·Sandbox·이 PC 기록으로 확인되는 건 에이전트가 먼저 확인함. 여기엔 실제 동료 PC·사내망·모니터·입력에서만 되는 것만.

- [ ] 배포 서명 개인 키 `~/.dogani/release_key` 백업 (잃으면 새 키를 동료 PC 에 넣을 방법이 재설치뿐)

동료 PC·실제 망

- [ ] v26.12.02.01 을 동료 PC 한 대가 받는지 (`%APPDATA%\dogani\app\version.json`). 이 PC 는 받음(12/02)
- [ ] 같은 이름 팀원 두 PC 가 둘 다 참여되고 `#id앞4글자` 로 보이는지 (`test_auth`·`test_sync`)
- [ ] 집 PC(VPN)가 초대장으로 참여해 읽고 쓰는지
- [ ] 호스트 IP 가 바뀐 뒤 PC 이름으로 다시 찾는지 (찾기·서명 확인은 `test_twopc`)

화면·입력

- [ ] Win+D 로 dogani 가 안 보이던 현상: 다시 생기면 어떤 상태인지(화면 밖·다른 창 밑) 보고 `모니터로 불러오기` 로 꺼내지는지
- [ ] 16:10 모니터에서 크기 맞춘 창 → 16:9 로 옮겼다 다시 연결하면 원래 크기로 돌아오는지
- [ ] `클릭 시 깨어나기` 를 켜고 dogani 창을 눌러도 다른 창 위로 안 올라오는지, 할일 창 열기·달력에서 날짜 눌러 띄운 할일 창은 보이는지
- [ ] 투명 상태에서 바탕화면 아이콘을 dogani 쪽으로 옮겼을 때 그 위치에 놓이는지
- [ ] 할일 창 `⋮⋮` 를 달력 창에 끌어 놓기
- [ ] 한글 입력 중 Enter·방향키, 한글 입력 상태에서 Ctrl+B 등 서식 단축키·고른 글자에 `*` 입력

## 다음 할 일

- [ ] X-dogani-Host·User 헤더: 서버는 더 안 읽음. 동료 PC 가 모두 새 버전이 된 뒤 보내는 쪽(`http_json`·`ClientHeaders`)과 CORS 허용 목록에서 지우기
- [ ] 큰 파일 나누기, 개발자 가이드·문서 사이트, 외부 달력 내보내기, 근무일·휴일 지정, 디자인 시스템 → ROADMAP.md

## 보류

- [ ] 설치 용량 줄이기 (이슈 #2)
- [ ] Release 다시 빌드: nodogani 를 지우기 전, 또는 런처·설치 파일을 고칠 일이 생겼을 때. `build.bat` → 최신 태그에 Release (`/release` 4절). 지금 Release(v26.11.23.01)의 내장 코드는 옛 주소라 리다이렉트에 기대지만, 다른 PC 는 태그로 새 주소를 받아서 급하지 않음 (설치 파일 500MB대를 다시 받게 됨)
  - 그때 `installer.iss` `[UninstallRun]` taskkill 도 지움: 켜 둔 채 제거하면 `AppMutex` 에서 먼저 멈춰 taskkill 까지 안 감 (12/02 `tools/sandbox.py`)
- [ ] 옛 조직 nodogani 삭제: 위 Release 를 모든 PC 가 받은 뒤 (그전에는 지우지 않고 둠)
- [ ] v26.11.18 설정 옮기기(`migrate_spaces`·`LEGACY_TEAM_SPACE`) 걷어내기: 동료 PC 가 모두 v26.11.18 이후가 된 뒤
