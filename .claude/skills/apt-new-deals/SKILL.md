---
name: apt-new-deals
description: 송파성원상떼빌에 새로 신고된 실거래와 서울·경기 청약 공고를 확인해 대시보드 맨 위 공고 목록을 갱신·배포하고, 변동이 없는 날에도 매일 대시보드 웹 링크와 파워포인트를 메일로 보낸다. 매일 저녁 예약 실행이나 "신규 거래 확인해줘", "신규 거래 메일 보내줘" 요청에 사용한다.
---

# 부동산 리포트 메일

**신규 거래나 새 청약 공고가 없어도 매일 18:48 KST에 한 통을 보낸다.** 변동이 없으면 메일 맨 위에 "변동 없음"이라고 적는다. 하루에 한 통을 넘기지 않는다.

매일 실행할 때는 **0. 서울·경기 청약 공고 갱신**을 먼저 하고 아래 순서로 간다. 공고 갱신이 실패해도 거래 확인과 발송은 계속한다.

## 0. 서울·경기 청약 공고 갱신 (대시보드 맨 위)
1. `git pull --ff-only origin main` 뒤 `python3 .claude/skills/apt-new-deals/notices.py show`로 지금 목록을 본다.
2. 서울과 경기도 공고를 찾는다. 새 공고, 정정된 일정, 오늘·내일 마감을 본다.
   - 청약홈: [분양](https://www.applyhome.co.kr/ai/aia/selectAPTLttotPblancListView.do), [무순위·임의공급](https://www.applyhome.co.kr/ai/aia/selectAPTRemndrLttotPblancListView.do). curl에는 빈 응답이 오므로 설치된 Playwright로 연다. 상세는 같은 경로의 `selectAPTLttotPblancDetail.do?houseManageNo=번호&pblancNo=번호`, `selectAPTRemndrLttotPblancDetailView.do?houseManageNo=번호&pblancNo=번호&houseSecd=구분`이며 번호는 목록 행의 `data-hmno`·`data-pbno`·`data-hsecd`에 있다. 목록은 최신 10건씩 나오니 지난 확인일까지 넘겨 본다.
   - 참고(민간임대·오피스텔): 청약홈 [오피스텔·민간임대 목록](https://www.applyhome.co.kr/ai/aia/selectOtherLttotPblancListView.do)과 상세 `selectPRMOLttotPblancDetailView.do?houseManageNo=번호&pblancNo=번호&houseSecd=구분`. 청년안심주택 추가모집은 서울시 누리집(soco.seoul.go.kr)이 허용 목록에 없으므로 웹 검색으로 확인한다. 이런 공고는 `"kind": "참고"`를 붙인다. 주택 건수에 더하지 않고 "주택 N건 + 참고 M건"으로 적는다.
   - 링크: `url`에는 공식 기관 주소만 적는다. 열어서 공고명을 확인한 개별 상세 주소가 먼저이고, 없으면 공식 목록 주소(SH `https://www.i-sh.co.kr`, 청년안심주택 `https://soco.seoul.go.kr/youth/main/main.do`)를 적는다. 번호를 추측하지 않는다. 기사 주소는 분석 JSON의 `sources`에만 넣는다. PPTX는 목록 링크에 `(목록)`을 붙이고, 링크가 없는 행이 있으면 만들기를 멈춘다.
   - LH: [임대 공고](https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancList.do?mi=1026)에서 지역이 서울특별시나 경기도인 것. 상세는 같은 경로의 `selectWrtancInfo.do?panId=…&ccrCnntSysDsCd=…&uppAisTpCd=…&aisTpCd=…&mi=1026`이고 값은 목록 링크의 `data-id1`~`data-id4`다. 상세에서 규모와 접수 시작일도 확인한다. 전국 공고는 주택이 서울·경기에 있으면 넣는다.
   - SH: robots.txt가 Claude의 접근을 금지하므로 사이트를 열지 않는다. 웹 검색으로 확인하고 `src`를 `공식 원문 미확인(웹 검색 기반)`으로 적는다.
   - 경기도 공공주택(GH 등): 웹 검색으로 확인하고 같은 표시를 한다. 허용된 도메인은 위 세 곳뿐이니 새 도메인을 추가하지 않는다.
   - 접속이 막히면 우회하지 말고 웹 검색으로 확인해 같은 표시를 한다.
3. 새로 찾았거나 바뀐 공고를 임시 폴더의 JSON 배열로 적는다. 없으면 `[]`. 항목은 `name, gu, place, type, size, posted, start, end, when, cond, src, url`(민간임대·오피스텔은 `kind`도)이고 날짜는 `YYYY-MM-DD`다. 확인하지 못한 값은 비우거나 "미확인"으로 쓰고 추정하지 않는다. 송파구 공고는 `gu`를 `송파구`로 적으면 맨 위에 나온다. 경기도 공고는 `gu`를 `경기 평택시`처럼 적는다.
   `python3 .claude/skills/apt-new-deals/notices.py apply <파일>`
   아무 곳도 확인하지 못한 날은 `apply`를 하지 않는다. 확인일이 거짓으로 바뀌기 때문이다.
4. 푸시하고 배포한다. `snapshot`은 반드시 `false`로 둔다. `true`면 옛 거래 데이터가 올라간다.
```
git add 부동산.html && git commit -m "서울·경기 청약 공고 갱신" && git push origin main
gh api -X POST repos/{owner}/{repo}/actions/workflows/update.yml/dispatches -f ref=main -f 'inputs[snapshot]=false'
```
5. 실행이 끝날 때까지 기다려(약 3~10분) 성공과 사이트의 공고 확인일을 본다. 실패하면 한 번만 다시 실행하고, 또 실패하면 원인을 알린다.

`notices.py` 마지막 줄의 `new`는 메일로 안내한 적 없는 공고, `soon`은 오늘·내일 마감하는 공고다. `new`는 메일을 보낸 뒤 4번에서 안내한 것으로 기록한다.

## 순서
1. 저장소를 최신으로 받는다: `git pull --ff-only origin main`. `python-pptx`가 없으면 `pip install python-pptx`.
2. 확인한다: `python3 .claude/skills/apt-new-deals/report.py check --out <임시 폴더>`. 이어서 그 수치로 오늘의 분석을 쓰고 `--extra <분석.json>`을 붙여 한 번 더 실행한다. 메일과 PPTX에 함께 들어가고 PPTX는 20장 이상이 된다.
   - 사고 공식 10개(예약 지침에 있음) 중 2개를 골라 섞는다. 분석은 5장·1,500자 이상, 실행 아이디어는 10개·3,000자 이상이며 모자라면 프로그램이 멈춘다.
   - 형식: `{"formulas": "", "market": [["항목", "내용"]], "market_src": "", "market_url": "", "analysis": [{"title": "", "table": [["머리"], [["칸"]]], "paras": [""]}], "ideas": [["청약|매매|전세", "제목", "근거", "실행", "확인"]], "todo": [["날짜", "할 일", "완료 기준"]], "unknown": ["미확인 항목"], "rechecked": ["전회와 대조한 것"], "rr": [["선택", "보상", "위험", "R:R", "그만둘 조건", "판단"], [["…"]]], "sources": [["자료", "https://주소"]]}`. 분석 안에 "반대 시나리오"로 시작하는 문단과 `sources`가 꼭 있어야 한다. `market`과 `table`은 없어도 된다. 분석에 `"kind": "twin"`(쌍둥이 비교표)과 `"kind": "risk"`(손익 지도)를 붙이면 검토 스크립트 [5], [6]에 들어간다.
   - 숫자는 확인한 실거래·공고·보도만 쓰고 출처를 적는다. 공식의 점수는 판단값이라고 밝힌다. 가격을 예측하지 않는다.
   - 시세 비교(`picks`): 주변 실거래·KB시세·호가를 두 곳 이상 직접 비교해 10% 이상 또는 1억 이상 싼 단지(또는 입지 경쟁력이 뚜렷한 단지)만 최대 3~5곳 넣는다. 형식은 `{"name": "공고 목록의 이름 그대로", "tag": "시세차익|주목", "basis": "비교 기준일과 출처", "compare": [["단지", "면적", "가격", "기준일", "차액", "할인율"], [["공고 자신"], ["비교 1"], ["비교 2"]]], "cost": "", "merits": "", "cons": "", "qualify": ""}`. 비교 시세를 확인하지 못하면 넣지 않고 `unknown`에 `주변 시세 미확인 — 상세 제외(표 1행만 유지)`라고 적는다. 한 곳도 없으면 "금일 주변 시세 대비 특출 장점 단지 없음"이 나온다.
3. 마지막 줄 JSON의 `status`에 따라 처리한다.

| status | 할 일 |
|---|---|
| `none` | 변동 없음 메일이 만들어져 있다. 발송 절차를 따른다. |
| `new` | 발송 절차를 따른다. |
| `baseline` | 비교 기준을 처음 등록하는 날이다. 발송 절차를 따른다. |
| `stale` | 0번에서 방금 배포했다면 1~2분 뒤 다시 확인한다. 아니면 `update.yml`을 한 번 실행하고(약 2~10분) 끝나면 2번을 다시 한다. 또 `stale`이면 만들어진 메일(맨 위에 갱신 지연 표시)을 그대로 보내고 원인을 알린다. |
| `not_ready` | 1~2분 뒤 한 번 더 확인한다. 또 `not_ready`면 첨부 없이 만들어진 메일을 보내고 이유를 알린다. |

### 발송 절차 (매일)
메일과 PPTX는 프로그램이 만든다. 순서를 바꾸거나 문장을 고치지 않는다.
- 메일: 3초 결론(① 오늘 결론 ② 직전 대비 ③ 내일 할 일 3가지) → 송파구 우선 한 줄 → 내일 공고 예고(D-1) → 변동 문구 → 대시보드 링크 → 진행 중인 서울·경기 청약 → 신규 거래
- PPTX(20장 이상): 3초 결론(1페이지, 오른쪽 위에 클릭 가능한 `대시보드: https://maxkanghoil-beep.github.io/seoul-apt-dashboard/` 링크) → 01 SUMMARY(KPI 카드) → 서울·경기 청약 공고 표(주택 7건마다 한 장, D-day) → 참고(민간임대·오피스텔) 표 → D-Day 카운터 → 시세 비교 상세 → 02 DEEP DIVE → 송파성원상떼빌 요약 → 가격 변화 → 3년 추이 → 전세가율 → 최근 거래 → 시장 배경 → 사고 공식 분석 → R:R 의사결정표 → 03 실행 아이디어 → 날짜별 실전 카드 → Sources
- 사흘 안에 접수가 끝나는 공고에는 `[마감임박]`이 붙는다.
- 검토 스크립트(TXT): [1]~[11] 전체가 PPTX와 함께 만들어진다. 해당 없는 항목은 사유가 남는다. 형식을 바꾸면 `data/report_history.json` 맨 위에 `[날짜, 내용, [장 제목에 든 말]]`을 더한다.
- 이틀 이상 지난 거래와 통계에는 `[구버전 · MM/DD]`가 붙는다. `market` 항목에는 직접 적는다.
- 신규 거래가 없으면 거래 표 대신 "송파성원상떼빌 신규 거래 변동 없음" 한 줄만 쓴다. 최근 거래로 채우지 않는다.

 "변동 없음"은 오늘 확인한 경우에만 나온다. 확인하지 못한 날에 직접 "변동 없음"이라고 쓰지 않는다.
1. 보낸 메일함에서 JSON의 `subject`(`부동산 리포트 (YYYY-MM-DD) 클로드`)와 같은 제목을 찾는다. 이미 있으면 다시 보내지 않고 4번으로 간다.
2. `mail` 파일 내용을 그대로 본문(HTML)으로, `subject` 제목으로 보낸다. 첨부는 JSON의 `attachments`에 든 **PPTX와 검토 스크립트(TXT) 두 개만** 붙인다. 파일명은 `부동산_리포트 MMDDHHMM.pptx`, `부동산_리포트 검토 스크립트 MMDDHHMM.txt`다. `부동산.html`(약 7.6MB)은 Gmail 첨부 용량 제한(인코딩 포함 10MB, 약 7.5MB) 때문에 **첨부하지 않는다**. 대신 본문에 크게 들어 있는 웹 배포 링크(`https://maxkanghoil-beep.github.io/seoul-apt-dashboard/`)로 대시보드를 본다.
3. 받는 주소는 예약 작업이나 사용자가 지정한 주소만 쓴다. 공개 저장소이므로 주소를 파일에 적지 않는다.

### 4. 기록
메일이 실제로 발송된 뒤에만 한다. 발송에 실패하면 기록하지 않아야 다음 날 다시 신규로 안내한다. `not_ready`면 첫 줄(`report.py mark`)은 건너뛴다.
```
python3 .claude/skills/apt-new-deals/report.py mark --out <같은 임시 폴더>
python3 .claude/skills/apt-new-deals/notices.py mark
git add data/sent.json 부동산.html && git commit -m "보낸 거래 기록" && git push origin main
```
변경된 것이 없으면 커밋하지 않는다. 다시 배포하지 않아도 된다.

## 지킬 점
- 데이터는 GitHub Actions가 매일 오후 5시 17분(예약이 늦어질 수 있음)에 서울 열린데이터광장에서 받는다(Secrets의 `SEOUL_OPENAPI_KEY`, 기존 `SEOUL_KEY`도 인식). 자료가 계속 `stale`이면 이 키가 없거나 틀린 것이다.
- 숫자를 직접 고치거나 추정해 채우지 않는다. 프로그램 결과만 쓴다.
- 신규 거래는 "새로 신고된 거래"다. 계약일은 며칠에서 한 달 전일 수 있다.
- **PPTX 1페이지(표지·3초 결론)에는 공개 대시보드 링크 `대시보드: https://maxkanghoil-beep.github.io/seoul-apt-dashboard/`를 클릭 가능한 하이퍼링크로 반드시 넣는다.**
- **메일에는 `부동산.html`(약 7.6MB)을 첨부하지 않는다.** 용량 제한 때문에 본문에 웹 배포 링크 `https://maxkanghoil-beep.github.io/seoul-apt-dashboard/`를 크게 넣고, PPTX(권장 2MB 이하, 5MB 미만)와 검토 스크립트만 첨부한다.
- 보낸 뒤 신규 건수, 발송 시각(KST), messageId를 짧게 알린다.
