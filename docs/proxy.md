# 캐싱 리버스 프록시 (오라클 무료 VM 등)

홈서버를 직접 공개하지 않고, 외부 VM의 nginx가 TLS·접속 제한·캐시를 맡습니다. 큰 파일(곡 zip·차트 청크·사전 청크)은 VM의 캐시에서 나가므로 홈서버 회선과 DB 부하가 줄고, 홈서버 IP는 드러나지 않습니다.

```
클라이언트 ──https──▶ VM nginx (TLS, IP별 제한, 캐시) ──터널(Tailscale)──▶ 홈서버 EBMS :8000
```

## 권한 확인과 캐시

캐시된 파일도 요청마다 홈서버에 권한을 묻습니다. 로그인하지 않았거나 티켓이 없는 사람은 캐시에 있어도 받을 수 없습니다.

1. 클라이언트가 `/api/pre/chart/{id}`, `/api/pre/asset/{id}`, `/api/play/song/{id}`를 요청합니다.
2. nginx가 본문을 보내기 전에 홈서버의 `/api/proxy/authz`에 원래 요청의 `Authorization`·쿠키·`Range`·`If-None-Match`를 넘겨 묻습니다(`auth_request`). 홈서버는 로그인을 확인하고, 곡이면 티켓을 쓰고, 사전 청크면 사용량을 더한 뒤 그 파일의 sha256을 알려줍니다.
3. 거부면 원래 응답(`401`, `404`, `410`, `429` + `Retry-After`)을 그대로 돌려줍니다. `410`은 지운 곡이고, 이 줄을 넣기 전의 프록시 설정은 `403`으로 돌려주므로 설정을 다시 적용하세요. 통과면 `경로|sha256`을 키로 캐시에서 보냅니다.
4. 캐시에 없으면 nginx가 같은 경로를 비밀값(`X-Ebms-Proxy-Secret`)과 함께, 사용자 정보는 빼고 요청해 채웁니다. 홈서버는 비밀값이 맞으면 인증·차감 없이 본문만 보냅니다(차감은 2에서 끝남).

- 키에 sha256이 들어가므로 곡이 바뀌면 새로 받고, 옛 항목은 `inactive`(기본 30일) 동안 쓰이지 않으면 지워집니다. 캐시 크기는 `EBMS_CACHE_MAX_SIZE`(기본 20g)를 넘지 않게 오래된 것부터 지웁니다.
- 같은 파일을 여러 명이 처음 동시에 받아도 홈서버에서는 한 번만 받습니다(`proxy_cache_lock`).
- 매니페스트, 해시 목록, 사전 파일 하나(`/api/pre/song/{id}/file`), 로그인·관리자 페이지는 캐시하지 않고 그대로 넘깁니다.
- 비밀값 헤더는 클라이언트가 보내도 nginx가 지우거나 덮어씁니다. 홈서버는 터널로만 열려 있어 VM 밖에서는 닿지 않습니다.

**캐시 확인(`/api/play/song/{id}/source`)**: 곡 zip이 캐시에 있는지만 보는 경로입니다. 먼저 `/api/proxy/authz`로 로그인만 확인하고(티켓·사용량·다운로드 기록 없음), 받은 그 곡의 지금 sha256으로 곡 zip과 같은 키(`/api/play/song/{id}|sha256`)를 찾습니다. 있으면(HIT) 본문 없이 헤더만 답하고, 곡 zip의 `Content-Disposition`·`ETag`·`X-Content-SHA256`은 숨깁니다. 없으면 홈서버가 pixeldrain 링크를 답합니다(캐시하지 않음, [download.md](download.md)). 클라이언트가 보낸 `?sha256=`은 캐시 키에 쓰지 않습니다. **HEAD만 허용합니다**(`limit_except HEAD`). GET을 열면 캐시된 곡 zip이 티켓 없이 나가므로 나머지 메서드는 `403`입니다. 이 블록을 넣기 전의 프록시는 이 경로를 홈서버로 넘기므로 항상 캐시 없음으로 보입니다(동작은 함).

티켓·사용량 규칙은 직접 받을 때와 같습니다([download.md](download.md)). 사전 청크 사용량은 요청한 바이트(Range면 그 길이)를 요청 때 더하고, 월 한도를 넘은 사용자는 연결마다 `pre_throttled_kbps`로 감속합니다(nginx `limit_rate`). 동시 연결은 nginx가 IP별로 제한합니다(아래).

## 접속 제한(DDoS 완화)

`deploy/proxy/nginx/`의 기본값입니다. 필요하면 VM의 `/etc/nginx/conf.d/ebms-common.conf`와 사이트 설정을 고칩니다.

| 대상 | IP당 제한 |
| --- | --- |
| 전체 동시 연결 | 32 |
| 큰 파일 요청 | 초당 10개(순간 200) |
| 로그인·세션 발급(`/auth/`, `/login`, `/api/auth/`) | 분당 30개(순간 20) |
| 나머지 | 초당 20개(순간 100) |

넘으면 `429`입니다. 느린 연결로 버티는 공격에 대비해 헤더·본문 대기 시간을 짧게 둡니다. 대역폭을 채우는 대규모 공격은 VM 한 대로 막을 수 없으니, 그 경우에는 VM 앞에 Cloudflare 같은 프록시를 더 두는 것을 고려하세요.

## 설치

### 1. 홈서버와 VM 연결(Tailscale)

홈서버 포트를 인터넷에 열지 않고 VM에서만 닿게 합니다.

1. 홈서버와 VM에 각각 설치하고 같은 계정으로 로그인합니다.

   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up
   ```

2. 홈서버에서 EBMS 포트를 tailnet에만 엽니다. EBMS는 지금처럼 `127.0.0.1`에 바인딩된 채로 둡니다. stage도 쓰면 8001도 같은 식으로 엽니다.

   ```bash
   sudo tailscale serve --bg --tcp 8000 tcp://127.0.0.1:8000
   sudo tailscale serve --bg --tcp 8001 tcp://127.0.0.1:8001   # stage
   ```

3. 홈서버의 tailnet 주소를 확인합니다(`tailscale ip -4`, 예: `100.64.0.10`). VM에서 `curl http://100.64.0.10:8000/api/version`이 응답하면 됩니다.

### 2. 홈서버 env

`/opt/ebms/release.env`(stage는 `stage.env`)에 추가하고 다시 배포하거나 `docker compose ... up -d`로 올립니다.

```bash
EBMS_PUBLIC_URL=https://ebms.example.com     # VM의 도메인
EBMS_PROXY_SECRET=<openssl rand -hex 32 결과>  # 단계마다 다른 값
EBMS_FORWARDED_ALLOW_IPS=<docker 브리지 게이트웨이>
```

`tailscale serve`가 호스트의 `127.0.0.1`로 넘기므로, 컨테이너에서는 호스트 프록시와 같이 docker 브리지 게이트웨이에서 온 요청으로 보입니다. 확인: `docker network inspect ebms-release_default --format '{{(index .IPAM.Config 0).Gateway}}'`. 이 값을 넣어야 로그와 로그인 기록에 실제 접속 IP가 남습니다([deployment.md](deployment.md#tls-리버스-프록시-필수)).

OAuth 앱의 리다이렉트 주소도 새 도메인(`https://ebms.example.com/auth/<oauth>/callback`)으로 바꿉니다([auth.md](auth.md)).

### 3. VM

1. 도메인의 A 레코드를 VM의 공인 IP로 둡니다.
2. 오라클 콘솔에서 VM 서브넷의 **Security List**(또는 NSG)에 TCP 80, 443 수신(0.0.0.0/0)을 추가합니다. VM 안의 iptables는 설치 스크립트가 엽니다.
3. VM(Ubuntu 22.04/24.04)에서 실행합니다.

   ```bash
   git clone https://github.com/alsrjs0725/ebms_server.git
   cd ebms_server/deploy/proxy
   sudo EBMS_DOMAIN=ebms.example.com EBMS_ORIGIN=100.64.0.10:8000 \
        EBMS_PROXY_SECRET=<release.env와 같은 값> EBMS_ACME_EMAIL=me@example.com ./setup.sh
   # stage도 쓰면
   sudo EBMS_NAME=stage EBMS_DOMAIN=stage.ebms.example.com EBMS_ORIGIN=100.64.0.10:8001 \
        EBMS_PROXY_SECRET=<stage.env와 같은 값> EBMS_ACME_EMAIL=me@example.com ./setup.sh
   ```

   nginx·certbot을 설치하고, Let's Encrypt 인증서를 받고(자동 갱신), 설정을 `/etc/nginx/`에 넣습니다. 다시 실행해도 됩니다. 캐시 크기는 `EBMS_CACHE_MAX_SIZE=40g`처럼 바꿉니다(부트 볼륨 여유보다 작게).

4. 확인

   ```bash
   curl https://ebms.example.com/api/version
   curl -i https://ebms.example.com/api/play/song/1        # 401
   ```

   로그인한 클라이언트로 같은 곡을 두 번 받으면 두 번째 응답 헤더에 `X-Cache-Status: HIT`가 붙습니다.

### Nginx Proxy Manager로 설치

3단계의 `setup.sh` 대신 Nginx Proxy Manager(NPM) 컨테이너를 쓸 수 있습니다. 설정 내용은 같고 넣는 위치만 다릅니다(`deploy/proxy/npm/`). 1·2단계(Tailscale, 홈서버 env)와 도메인·Security List는 그대로 합니다.

1. VM에 Docker를 설치하고 `deploy/proxy/npm/docker-compose.yml`을 VM의 폴더(예: `~/npm`)에 둡니다. 기존 NPM을 옮겨 온다면 기존 `data`, `letsencrypt` 폴더를 같은 폴더에 복사합니다.
2. `deploy/proxy/npm/http_top.conf`를 `~/npm/data/nginx/custom/http_top.conf`로 복사하고 `<EBMS_ORIGIN_HOST>`를 홈서버 Tailscale IP로 바꿉니다(캐시 크기는 `max_size`). 홈서버 포트가 8000·8001이 아니면 `upstream`·`map`의 포트도 맞춥니다. 그다음 `docker compose up -d`로 띄웁니다.
3. 컨테이너에서 홈서버에 닿는지 확인합니다: `docker compose exec npm curl -s http://100.64.0.10:8000/api/version`
4. 관리 화면(`ssh -L 8181:127.0.0.1:81 ubuntu@<VM_IP>` 후 `http://localhost:8181`)에서 프록시 호스트를 만들거나 기존 것을 고칩니다.
   - **Details**: Domain `ebms.example.com`, Scheme `http`, Forward Hostname `100.64.0.10`, Port `8000`(stage는 `8001`). Block Common Exploits는 켜고, Cache Assets는 끕니다.
   - **SSL**: Let's Encrypt 인증서를 발급하고 Force SSL, HTTP/2를 켭니다.
   - **Advanced**: `deploy/proxy/npm/advanced.conf` 내용을 붙여넣고 `<EBMS_PROXY_SECRET>` 두 곳을 홈서버 env의 값으로 바꿉니다.
5. 3단계 4번의 확인 방법 그대로 401과 `X-Cache-Status: HIT`를 확인합니다.

- 관리 화면(81)은 Security List에 열지 마세요. compose가 `127.0.0.1`에만 엽니다.
- Docker가 연 80·443은 VM의 iptables INPUT 규칙과 상관없이 열립니다. 외부 차단은 Security List가 맡습니다.
- Advanced에 `location / {`를 넣으면 NPM이 기본 위치를 만들지 않으니 넣지 마세요.

### 4. 클라이언트

클라이언트에 등록한 서버 주소를 새 도메인(`https://ebms.example.com`)으로 바꿉니다.

## 운영

- 비밀값을 바꾸면 홈서버 env와 VM 설정을 함께 바꿉니다(VM은 `setup.sh`를 새 값으로 다시 실행). 둘이 다르면 큰 파일 요청이 `500`이 됩니다.
- 캐시 비우기: `sudo rm -rf /var/cache/nginx/ebms/* && sudo systemctl reload nginx`
- 로그: `/var/log/nginx/access.log`, `/var/log/nginx/error.log`(NPM은 `~/npm/data/logs/proxy-host-*_access.log`, `*_error.log`)

### 로그 보관

VM의 접근·오류 로그에는 접속 IP(접근 로그는 User-Agent·Referer·경로도)가 남습니다. 바꾸면 개인정보 처리방침의 보유기간도 함께 고칩니다.

| 설치 방식 | 설정 | 보관 |
| --- | --- | --- |
| Nginx Proxy Manager | `deploy/proxy/npm/logrotate.conf`(compose가 컨테이너의 `/etc/logrotate.d/nginx-proxy-manager`에 붙임). NPM이 이틀마다 logrotate를 돌림 | 주 단위 회전 × 4개: 지금 파일 + 4주, 최대 약 6주 |
| `setup.sh`(VM의 nginx) | Ubuntu nginx 패키지 기본 `/etc/logrotate.d/nginx`(매일 회전, `rotate 14`) | 약 14일 |

NPM은 기본값이 접근 로그 4주, 오류 로그 10주이고 이미지 버전에 따라 바뀔 수 있어 저장소의 `logrotate.conf`로 고정합니다. logrotate 상태 파일은 `./logrotate-state`에 남겨 컨테이너를 다시 만들어도 회전 주기가 처음부터 다시 세어지지 않게 합니다.

이미 띄운 NPM에 적용하려면 VM에서:

```bash
cd ~/npm
# 저장소의 deploy/proxy/npm/docker-compose.yml, logrotate.conf를 이 폴더로 복사한 뒤
mkdir -p logrotate-state
docker compose up -d                                         # 컨테이너를 새 설정으로 다시 만듦
docker compose exec npm logrotate -d /etc/logrotate.d/nginx-proxy-manager   # 설정 확인(실제로 돌리지 않음)
ls -la data/logs/                                            # .gz가 5개 이상 쌓이지 않는지 몇 주 뒤 확인
```

`setup.sh`로 설치했다면 `cat /etc/logrotate.d/nginx`로 `rotate` 값을 확인합니다.
- `EBMS_PROXY_SECRET`을 비우면 연동이 꺼지고 다운로드를 홈서버가 직접 처리합니다(`/api/proxy/authz`는 404).
