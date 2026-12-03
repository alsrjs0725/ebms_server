# 다운로드 API (사전 / 플레이)

클라이언트 입장에서 다운로드는 두 단계입니다.
- **사전 다운로드(= 동기화)**: 차트 청크, 매니페스트, 사전 청크(배너·스테이지파일·프리뷰 등)를 바뀐 청크만 미리 받습니다.
- **플레이 다운로드**: 곡을 처음 플레이할 때 곡 zip 전체를 받습니다.

다운로드는 두 갈래이고 둘 다 로그인(Bearer 세션키 또는 웹 쿠키)이 필요합니다. 없거나 만료된 세션은 `401`입니다. 서버는 경로만 보고 어느 할당량에서 뺄지 정합니다.

| 구분 | 메서드·경로 | 설명 |
| --- | --- | --- |
| 사전 | GET `/api/pre/charthash` | 차트 청크별 SHA-256 |
| 사전 | GET `/api/pre/chart/{chunk_id}` | 차트 청크 zip (Range 지원) |
| 사전 | GET `/api/pre/manifest/hash`, `/api/pre/manifest/{chunk_id}` | 매니페스트. `files`의 각 항목에 `kind`(`pre`/`play`) |
| 사전 | GET `/api/pre/assethash`, `/api/pre/asset/{chunk_id}` | 사전 청크. 속한 난이도표 조합이 같은 곡을 8곡까지 묶어 사전 파일(차트 제외)을 담은 zip (Range 지원). 청크 번호는 곡 id와 무관합니다 |
| 사전 | GET `/api/pre/sizes` | 차트·사전 청크별 SHA-256과 크기. 클라이언트가 동기화 전에 받을 용량을 계산합니다 |
| 사전 | GET `/api/pre/song/{song_id}/file?path=<zip 안 경로>` | 사전 청크가 아직 없을 때 쓰는 대체 경로. 곡의 사전 파일 하나를 압축을 풀어 보냅니다. `ETag`/`If-None-Match` 지원. `kind`가 `pre`가 아니면 `403` `not a pre-download file`, 없으면 `404`, 지운 곡(결번)이면 `410` |
| 플레이 | GET `/api/play/song/{song_id}` | 곡 zip 전체(Range 이어받기 지원). 본문을 보낼 때 티켓 1개 |
| 플레이 | HEAD `/api/play/song/{song_id}/source?sha256=<곡 zip sha256>` | 곡 zip을 어디서 받을지(티켓 없음). 아래 "받을 곳 고르기" |
| 플레이 | POST `/api/play/song/{song_id}/pixeldrain` | pixeldrain에서 받기 직전에 부름. 서버 다운로드와 같은 티켓 1개(grant 안 재차감 없음). `204`, 티켓 없으면 `429` + `Retry-After`, 패키지 없는 곡은 `404`(차감 없음). 기록은 `pixeldrain`/`pixeldrain_free` |

**사전/플레이 판정**: 곡을 등록할 때(기존 곡에 파일을 더하면 다시) 정합니다. 다음은 `pre`, 나머지(키음, BGA 등)는 `play`입니다.
- 차트 파일
- 차트 헤더 `#BANNER`·`#STAGEFILE`·`#BACKBMP`(이미지), `#PREVIEW`(오디오)가 가리키는 파일. 헤더 값의 확장자가 그 형식이 아니면(확장자 없음 포함) 무시합니다. 헤더 경로는 대소문자·`\`를 무시하고, 실제 파일 확장자가 달라도 같은 형식(이미지끼리, 오디오끼리)이면 같은 파일로 봅니다.
- 차트와 같은 폴더에서 이름이 `preview`로 시작하는 오디오 파일. 단 `#WAVxx`·`#BMPxx`가 가리키는 파일(키음·BGA)은 뺍니다.

**서버가 만든 미리듣기**: 사전 파일인 오디오(preview 음원)가 없는 곡은 서버가 차트의 키음을 섞어 미리듣기 음원을 만듭니다. 곡 zip에는 없고, 매니페스트의 `preview` 항목(`path`·`size`·`crc32`)과 사전 청크(`{song_id}/{path}`), `/api/pre/song/{song_id}/file?path=<path>`로 받습니다. 경로는 가장 큰 차트가 든 폴더의 `preview_ebms.ogg`입니다.
- Qwilight는 곡 고르는 화면에서 미리듣기할 때 키음·BGA를 모두 읽습니다. preview 음원이 있는 곡은 그 음원만 재생하므로, 클라이언트는 이 파일을 곡 폴더에 보여 주고 그 직후 Qwilight가 읽는 플레이 파일은 받지 않습니다(티켓을 쓰지 않음).
- 저작권·용량 때문에 일부러 음질을 낮춥니다: 30초, 모노 22050Hz, Vorbis 최저 품질(약 30kbps, 곡당 100KB 안팎).
- Qwilight의 하이라이트 위치부터 자릅니다(곡을 100칸으로 나눠 플레이 노트 밀도가 가장 크게 오르는 곳, 곡 가운데일수록 가중). 30초가 곡 끝을 넘으면 앞당기고, 첫 소리보다 앞서지는 않습니다.
- 차트는 곡에서 가장 큰 차트 하나를 씁니다. `#RANDOM`은 항상 1이 나온 것으로 봅니다.
- 서버를 시작할 때와 곡을 등록한 뒤 뒤에서 만들고(ffmpeg 필요, `EBMS_PREVIEW=0`이면 끔), 만든 곡의 사전 청크·매니페스트를 다시 만듭니다. 곡 zip이 바뀌면 다시 만듭니다.

**플레이 티켓**: 곡 1개당 1개를 쓰고, 차감 후 `grant_seconds`(기본 30분) 동안 같은 곡은 다시 받아도(Range 이어받기 포함) 차감하지 않습니다. 티켓은 `refill_seconds`(기본 60초)마다 1개씩 `max_tickets`(기본 5개)까지 찹니다. 티켓이 없으면 `429` + `Retry-After: <다음 티켓까지 초>` + `{"detail": "no download ticket"}`입니다. `304`·`416`·`404`·`410`은 차감하지 않습니다.

**사전 다운로드 사용량**: 보낼 바이트(Range면 그 길이, 매니페스트는 gzip이면 압축된 크기)를 요청 때 월별로 더하므로 중간에 끊긴 다운로드도 다 받은 것으로 셉니다. 월 경계는 KST 1일 0시입니다. 이번 달 사용량이 `pre_monthly_bytes`(기본 10GB)를 넘었으면 끊지 않고 연결마다 `pre_throttled_kbps`(기본 500Kbps)로 감속합니다. 해시 목록(`/hash`, `/charthash`, `/assethash`, `/sizes`)은 세지 않습니다. 첫 동기화는 모든 곡의 사전 파일을 받으므로 곡이 많으면 한 번에 한도를 넘을 수 있고, 넘은 뒤에는 감속된 속도로 마저 받습니다.

**받을 곳 고르기(서버가 트래픽에 따라 정함)**: 클라이언트는 곡 zip을 받기 전에 `HEAD /api/play/song/{id}/source?sha256=…`로 묻고, 자기 IP의 pixeldrain 무료 할당량이 남았는지를 `X-Ebms-Pixeldrain-Quota: 1|0`으로 알립니다(설정에서 pixeldrain을 끈 클라이언트는 `off`). 어느 경로든 곡 1개에 티켓 1개입니다.
1. **캐시에 있으면 서버(프록시)에서**: 캐싱 프록시(VM)가 홈서버에 로그인만 확인한 뒤(티켓 없음) 그 곡 zip(지금 sha256)이 캐시돼 있으면 `200` + `X-Cache-Status: HIT`로 답합니다. 클라이언트는 `/api/play/song/{id}`로 받습니다(캐시에서 나감).
2. **캐시에 없으면 홈서버 전송 슬롯에 따라**: 서버가 `204` + `X-Ebms-Route: server|pixeldrain|busy`로 답합니다. 슬롯은 일반(기본 2)개와 할당량 없는 사람 전용(기본 2)개이며, 관리자 페이지 전역 기본값(`origin_slots`·`origin_no_quota_slots`, `PUT /api/admin/settings`)에서 바꾸면 재시작 없이 새 판정부터 적용됩니다(저장한 값이 없으면 `EBMS_ORIGIN_SLOTS`·`EBMS_ORIGIN_NO_QUOTA_SLOTS`). 할당량이 남은 사람은 일반 슬롯이 비었으면 `server`, 다 찼으면 `pixeldrain`이고, 이때 `X-Ebms-Pixeldrain: [{"name","size","url"}]`(ASCII JSON)로 곡 차트와 많이 겹치는 gingerrush 패키지를 `GINGERRUSH_MAX_SOURCES`(2)개까지 줍니다(`server`면 빈 목록). 클라이언트는 `POST …/pixeldrain`으로 티켓 1개를 쓰고 7z를 받아 매니페스트와 크기·CRC가 같은 파일만 씁니다. 다 채우지 못하면 `/api/play/song/{id}`로 받고, grant 안이라 티켓을 두 번 쓰지 않습니다.
3. **할당량이 없으면 서버에서**: 할당량이 없거나(헤더 없는 옛 클라이언트 포함) 받을 패키지가 없는 곡은 항상 `server`입니다. 전용 슬롯 → 일반 슬롯 순으로 차지하고, 다 차 있어도 서버에서 받습니다(슬롯을 차지하지 않음).
4. **pixeldrain을 끈 사람(`off`)**: 일반 슬롯만 씁니다. 다 차 있으면 `busy`이고 클라이언트는 나중에 다시 시도합니다. 이미 서버에서 보내는 곡은 같이 받으므로 `server`입니다.

슬롯은 판정 때 잡아 두고 60초 안에 그 곡 zip 전송(프록시의 캐시 채우기 또는 직접 다운로드)이 시작되지 않으면 풉니다. 전송 중에는 유지하다 다 보내거나 끊기면 풉니다(최대 3시간). 같은 곡은 슬롯 하나를 같이 씁니다. 판정 없이 온 전송은 할당량 없는 사람처럼 슬롯을 잡습니다. 지금 쓰는 슬롯 수는 `GET /api/admin/gingerrush`의 `origin_pool`에 나옵니다. 서버 프로세스 하나의 메모리 상태라 재시작하면 비워집니다.

gingerrush 색인(패키지 링크·차트 sha256)은 `gingerrush_package`·`gingerrush_chart` 테이블에 두고 `EBMS_GINGERRUSH_REFRESH_HOURS`(기본 720 = 30일, 0이면 끔)마다 gingerrush 공개 API에서 통째로 다시 받습니다(약 200쪽, 쪽마다 2초 쉼). 색인이 비어 있으면 서버 시작 10분 뒤 처음 받습니다. 관리자 페이지 난이도표 화면에 상태와 "지금 갱신" 버튼이 있습니다(API: `GET /api/admin/gingerrush`, `POST /api/admin/gingerrush/refresh`). pixeldrain(`/api/filesystem/`·`/api/file/`)이 아닌 링크, 금지(banned) 패키지, 형식이 맞지 않는 항목은 버리고, 패키지 이름은 경로 구분자·제어 문자를 빼고 120자로 자릅니다. gingerrush 응답은 리다이렉트를 따라가지 않고 쪽당 32MB·2000쪽을 넘으면 실패로 보고 기존 색인을 둡니다.

## DB 파일 내보내기 (클라이언트 "DB 불러오기")

서버가 닫혀도 클라이언트가 파일만으로 동기화할 수 있게, 서버가 내려주는 데이터를 폴더 하나로 씁니다(`src/ebms_server/db_export.py`). 폴더는 `EBMS_DB_EXPORT_DIR`(기본 `var/export`), 주기는 `EBMS_DB_EXPORT_HOURS`(기본 24시간, 관리자 서버 설정에서 변경, 0이면 끔). 관리자 난이도표 화면에 상태와 "지금 내보내기" 버튼이 있습니다(`GET`·`POST /api/admin/db_export`). 이 폴더를 그대로 배포하면 됩니다(토렌트·pixeldrain 등).

- `ebms-db.json`: 목차. 청크별 sha256·크기·파일, 난이도표 목록·사전 청크 태그(`/api/pre/tables`와 같음), 곡→사전 청크, 곡별 gingerrush 패키지(`/api/play/song/{id}/source`와 같은 규칙), 전역 티켓 규칙(`max_tickets`·`refill_seconds`·`grant_seconds`, 클라이언트가 서버 없이 받을 때 로컬 티켓에 씀). 마지막에 바꿔 씁니다.
- `chart/`·`pre/`: 차트·사전 청크(API와 같은 바이트, 저장소 파일을 하드 링크하므로 같은 볼륨이면 용량을 거의 쓰지 않음). `manifest/`: 매니페스트 청크(gzip, 해시는 푼 JSON). `charts.*.json.gz`: `[차트 sha256, md5, 곡 id, 곡 zip 크기]`(사용자 난이도표를 로컬에서 맞춤).
- 파일 이름에 해시가 들어 있어 바뀐 청크만 새 파일이 생기고, 목차가 더 가리키지 않는 옛 파일은 지웁니다.

캐싱 리버스 프록시([proxy.md](proxy.md)) 뒤에서도 규칙은 같습니다(차감·사용량은 프록시가 묻는 `/api/proxy/authz`에서 셈).

`/api/me`에 남은 양이 나옵니다.

```json
{
  "tickets": {"available": 3, "max": 5, "refill_seconds": 60, "next_refill_at": 1791315327, "next_refill_in": 42},
  "pre": {"month": "2026-10", "used_bytes": 123456, "limit_bytes": 10737418240, "throttled_kbps": 500, "throttled": false}
}
```

`next_refill_at`은 다음 티켓 1개가 차는 시각(unix 초), `next_refill_in`은 그때까지 남은 초이고, 가득 차 있으면 둘 다 `null`입니다. 클라이언트 시계는 서버와 어긋날 수 있으므로 남은 시간은 `next_refill_in`으로 계산하세요.
