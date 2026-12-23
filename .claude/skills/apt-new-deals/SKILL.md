---
name: apt-new-deals
description: 송파성원상떼빌에 새로 신고된 실거래가 있는지 확인하고, 있을 때만 대시보드 웹 링크와 파워포인트를 메일로 보낸다. 매일 아침 예약 실행이나 "신규 거래 확인해줘", "신규 거래 메일 보내줘" 요청에 사용한다.
---

# 신규 거래 메일

신규 거래가 있는 날만 메일을 한 통 보낸다. 없는 날은 보내지 않는다.

## 순서
1. 저장소를 최신으로 받는다: `git pull --ff-only origin main`. `python-pptx`가 없으면 `pip install python-pptx`.
2. 확인한다: `python3 .claude/skills/apt-new-deals/report.py check --out <임시 폴더>`
3. 마지막 줄 JSON의 `status`에 따라 처리한다.

| status | 할 일 |
|---|---|
| `none` | 메일을 보내지 않는다. "신규 거래 없음" 한 줄만 남긴다. |
| `new` | 아래 발송 절차를 따른다. |
| `baseline` | 첫 실행이다. 메일 없이 4번(기록)만 하고, 기준으로 등록한 건수를 알린다. |
| `stale` | `update.yml`을 한 번 실행하고(약 2~10분) 끝나면 2번을 다시 한다. 또 `stale`이면 메일 없이 원인을 알린다. |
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
- 데이터는 GitHub Actions가 매일 새벽 서울 열린데이터광장에서 받는다(Secrets의 `SEOUL_OPENAPI_KEY`, 기존 `SEOUL_KEY`도 인식). 자료가 계속 `stale`이면 이 키가 없거나 틀린 것이다.
- 숫자를 직접 고치거나 추정해 채우지 않는다. 프로그램 결과만 쓴다.
- 신규 거래는 "새로 신고된 거래"다. 계약일은 며칠에서 한 달 전일 수 있다.
- **신규 거래 메일에는 `부동산.html`(약 7.6MB)을 첨부하지 않는다.** 용량 제한 때문에 본문에 웹 배포 링크 `https://maxkanghoil-beep.github.io/seoul-apt-dashboard/`를 크게 넣고, PPTX만 첨부한다. `report.py check`의 `attachments`에도 PPTX 파일 하나만 들어 있다.
- 보낸 뒤 신규 건수, 발송 시각(KST), messageId를 짧게 알린다.
