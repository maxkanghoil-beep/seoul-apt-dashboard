---
name: apt-new-deals
description: 송파성원상떼빌에 새로 신고된 실거래와 서울 청약 공고를 확인해 대시보드 맨 위 공고 목록을 갱신·배포하고, 조건에 맞으면 대시보드 웹 링크와 파워포인트를 메일로 보낸다. 매일 저녁 예약 실행이나 "신규 거래 확인해줘", "신규 거래 메일 보내줘" 요청에 사용한다.
---

# 신규 거래 메일

신규 거래가 있는 날만 메일을 한 통 보낸다. 없는 날은 보내지 않는다. 예약 작업 지침에 발송 조건이나 제목이 따로 있으면 그것을 따른다. 하루에 한 통을 넘기지 않는다.

매일 실행할 때는 **0. 서울 청약 공고 갱신**을 먼저 하고 아래 순서로 간다. 공고 갱신이 실패해도 거래 확인은 계속한다.

## 0. 서울 청약 공고 갱신 (대시보드 맨 위)
메일을 보내지 않는 날에도 한다.
1. `git pull --ff-only origin main` 뒤 `python3 .claude/skills/apt-new-deals/notices.py show`로 지금 목록을 본다.
2. 서울 공고만 찾는다. 새 공고, 정정된 일정, 오늘·내일 마감을 본다.
   - 청약홈: [분양](https://www.applyhome.co.kr/ai/aia/selectAPTLttotPblancListView.do), [무순위·임의공급](https://www.applyhome.co.kr/ai/aia/selectAPTRemndrLttotPblancListView.do). curl에는 빈 응답이 오므로 설치된 Playwright로 연다. 상세는 같은 경로의 `selectAPTLttotPblancDetail.do?houseManageNo=번호&pblancNo=번호`, `selectAPTRemndrLttotPblancDetailView.do?houseManageNo=번호&pblancNo=번호&houseSecd=구분`이며 번호는 목록 행의 `data-hmno`·`data-pbno`·`data-hsecd`에 있다. 목록은 최신 10건씩 나오니 지난 확인일까지 넘겨 본다.
   - LH: [임대 공고](https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancList.do?mi=1026)에서 지역이 서울특별시인 것.
   - SH: robots.txt가 Claude의 접근을 금지하므로 사이트를 열지 않는다. 웹 검색으로 확인하고 `src`를 `공식 원문 미확인(웹 검색 기반)`으로 적는다.
   - 접속이 막히면 우회하지 말고 웹 검색으로 확인해 같은 표시를 한다.
3. 새로 찾았거나 바뀐 공고를 임시 폴더의 JSON 배열로 적는다. 없으면 `[]`. 항목은 `name, gu, place, type, size, posted, start, end, when, cond, src, url`이고 날짜는 `YYYY-MM-DD`다. 확인하지 못한 값은 비우거나 "미확인"으로 쓰고 추정하지 않는다. 송파구 공고는 `gu`를 `송파구`로 적으면 맨 위에 나온다.
   `python3 .claude/skills/apt-new-deals/notices.py apply <파일>`
   아무 곳도 확인하지 못한 날은 `apply`를 하지 않는다. 확인일이 거짓으로 바뀌기 때문이다.
4. 푸시하고 배포한다. `snapshot`은 반드시 `false`로 둔다. `true`면 옛 거래 데이터가 올라간다.
```
git add 부동산.html && git commit -m "서울 청약 공고 갱신" && git push origin main
gh api -X POST repos/{owner}/{repo}/actions/workflows/update.yml/dispatches -f ref=main -f 'inputs[snapshot]=false'
```
5. 실행이 끝날 때까지 기다려(약 3~10분) 성공과 사이트의 공고 확인일을 본다. 실패하면 한 번만 다시 실행하고, 또 실패하면 원인을 알린다.

`notices.py` 마지막 줄의 `new`는 메일로 안내한 적 없는 공고, `soon`은 오늘·내일 마감하는 공고다. 메일에 공고를 담았으면 발송 뒤 `notices.py mark`를 실행해 커밋·푸시한다(다시 배포하지 않아도 된다).

## 순서
1. 저장소를 최신으로 받는다: `git pull --ff-only origin main`. `python-pptx`가 없으면 `pip install python-pptx`.
2. 확인한다: `python3 .claude/skills/apt-new-deals/report.py check --out <임시 폴더>`
3. 마지막 줄 JSON의 `status`에 따라 처리한다.

| status | 할 일 |
|---|---|
| `none` | 메일을 보내지 않는다. "신규 거래 없음" 한 줄만 남긴다. |
| `new` | 아래 발송 절차를 따른다. |
| `baseline` | 첫 실행이다. 메일 없이 4번(기록)만 하고, 기준으로 등록한 건수를 알린다. |
| `stale` | 0번에서 방금 배포했다면 1~2분 뒤 다시 확인한다. 아니면 `update.yml`을 한 번 실행하고(약 2~10분) 끝나면 2번을 다시 한다. 또 `stale`이면 메일 없이 원인을 알린다. |
| `not_ready` | 메일 없이 이유를 한 줄로 알린다. |

### 발송 절차 (`new`)
1. 보낸 메일함에서 JSON의 `subject`와 같은 제목을 찾는다. 이미 있으면 다시 보내지 않고 4번으로 간다.
2. `mail` 파일 내용을 그대로 본문(HTML)으로, `subject` 제목으로 보낸다. 첨부는 JSON의 `attachments`에 든 **PPTX 파일 하나만** 붙인다. `부동산.html`(약 7.6MB)은 Gmail 첨부 용량 제한(인코딩 포함 10MB, 약 7.5MB) 때문에 **첨부하지 않는다**. 대신 본문에 크게 들어 있는 웹 배포 링크(`https://maxkanghoil-beep.github.io/seoul-apt-dashboard/`)로 대시보드를 본다.
3. 받는 주소는 예약 작업이나 사용자가 지정한 주소만 쓴다. 공개 저장소이므로 주소를 파일에 적지 않는다.

### 4. 기록
메일이 실제로 발송된 뒤에만 한다. 발송에 실패하면 기록하지 않아야 다음 날 다시 보낸다.
```
python3 .claude/skills/apt-new-deals/report.py mark --out <같은 임시 폴더>
git add data/sent.json && git commit -m "보낸 거래 기록" && git push origin main
```

## 지킬 점
- 데이터는 GitHub Actions가 매일 오후 5시 17분(예약이 늦어질 수 있음)에 서울 열린데이터광장에서 받는다(Secrets의 `SEOUL_OPENAPI_KEY`, 기존 `SEOUL_KEY`도 인식). 자료가 계속 `stale`이면 이 키가 없거나 틀린 것이다.
- 숫자를 직접 고치거나 추정해 채우지 않는다. 프로그램 결과만 쓴다.
- 신규 거래는 "새로 신고된 거래"다. 계약일은 며칠에서 한 달 전일 수 있다.
- **신규 거래 메일에는 `부동산.html`(약 7.6MB)을 첨부하지 않는다.** 용량 제한 때문에 본문에 웹 배포 링크 `https://maxkanghoil-beep.github.io/seoul-apt-dashboard/`를 크게 넣고, PPTX만 첨부한다. `report.py check`의 `attachments`에도 PPTX 파일 하나만 들어 있다.
- 보낸 뒤 신규 건수, 발송 시각(KST), messageId를 짧게 알린다.
