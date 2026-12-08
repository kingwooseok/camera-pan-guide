# Camera Pan Guide

휴대폰으로 팬 촬영을 하며 회전 속도를 소리로 안내받고, 촬영 영상과 회전 기록을 함께 확인하는 웹앱입니다.

목표 각도와 시간을 정하면 촬영 중 빠름·적정·느림을 표시합니다. 촬영 후에는 속도 그래프에서 구간을 선택해 영상을 재생하고 두 촬영의 결과를 비교할 수 있습니다.

## 구성

- 브라우저: 카메라 녹화, 회전 센서, 안내음
- FastAPI: 촬영 저장·조회, 분석 요청, 촬영 조언
- C++: 수치적분·미분, Eigen 최소제곱, PCM WAV 생성
- SQLite 및 파일 볼륨: 촬영 기록 보관
- GitHub Actions와 Docker: 테스트 후 PC에 자동 배포

## PC에서 실행

Python 3.12와 Docker Desktop의 Linux 컨테이너 환경을 사용합니다. 저장소 폴더에서 실행합니다.

```powershell
Copy-Item .env.example .env
docker build --target runtime -t camera-pan-guide:local .
python scripts/deploy.py --image camera-pan-guide:local --revision local --no-pull --runtime-dir .runtime
```

[촬영 화면](http://127.0.0.1:8080/), [API 문서](http://127.0.0.1:8080/docs), [상태 확인](http://127.0.0.1:8080/health)을 열 수 있습니다.

휴대폰에서는 PC와 같은 Wi-Fi에 연결하고 HTTPS를 사용합니다. 아래 IP에 PC의 Wi-Fi IPv4 주소를 넣습니다.

```powershell
pip install cryptography==45.0.5
python scripts/make_certificate.py --ip 192.168.0.10 --out .runtime/certs
python scripts/deploy.py --image camera-pan-guide:local --revision local --no-pull --runtime-dir .runtime
```

휴대폰 Chrome에서 `http://PC주소:8080/setup/`를 열고 인증서를 다운로드합니다. 휴대폰 설정에서 **인증서 설치 → CA 인증서**를 선택해 `pan-guide-ca.crt`를 설치합니다. 갤럭시는 **보안 및 개인정보 보호 → 기타 보안 설정 → 기기 저장공간에서 설치**에서 찾을 수 있습니다. 촬영 주소는 `https://PC주소:8443/`입니다.

처음 연결할 때 아래 명령으로 PC에서 접속 코드를 확인하고 화면에 입력합니다. 촬영 기록과 영상은 연결한 기기에서 조회할 수 있습니다.

```powershell
python scripts/runner.py code .runtime
```

## 촬영하기

1. 휴대폰을 가로로 잡고 카메라를 준비합니다.
2. 센서 보정을 누릅니다. 정지 안내가 끝나면 같은 자세로 오른쪽으로 살짝 돌립니다.
3. 시작 방향으로 돌아온 뒤 목표 각도·시간·방향과 안내음 사용 여부를 선택합니다.
4. 촬영을 시작합니다. 낮은음은 느림, 높은음은 빠름을 뜻합니다.
5. 결과 그래프나 구간을 누르면 해당 위치부터 영상이 재생됩니다. 촬영 기록에서 두 항목을 선택하면 비교 표가 나옵니다.

영상과 세 축의 회전 기록은 `camera-pan-guide-data` Docker 볼륨에 저장됩니다. 재배포 후에도 유지됩니다. 센서 관측 비율과 공백 수는 결과 화면에서 볼 수 있습니다.

## 촬영 조언

`.env`의 `FACTCHAT_API_KEY`와 `FACTCHAT_MODEL`에 API 키와 모델 ID를 지정합니다. 서버는 OpenAI 호환 `/chat/completions/` API를 호출합니다. 기본 게이트웨이는 `.env.example`에 있습니다.

분석한 구간 ID와 속도를 보내고, 응답의 구간·조언 코드를 검증합니다. JSON 형식 오류는 한 번 재시도합니다. 사용할 응답이 없으면 기록 기반 조언을 표시합니다. `/api/metrics`에서 호출·실패·폐기·대체 횟수를 조회합니다.

## 테스트

```powershell
docker build --target test -t camera-pan-guide:test .
docker run --rm camera-pan-guide:test
docker run --rm camera-pan-guide:test node --test tests/motion.test.mjs
```

각도 적분, 불규칙 간격의 미분, 최소제곱, WAV, 센서 보정, 입력 검증, 저장 유지와 조언 검증을 검사합니다. 테스트의 LLM 응답은 주입한 가짜 클라이언트로 처리합니다.

## 자동 배포

PR에서는 테스트가 실행됩니다. main에 병합하면 테스트 성공 후 GHCR에 커밋별 Docker 이미지를 올리고 PC Runner가 배포합니다. `test` 실패 시 `publish`와 `deploy`는 실행되지 않습니다.

Runner에는 `self-hosted`, `Windows`, `X64`, `camera-pan-guide` 라벨을 지정합니다. 저장소 Secret `FACTCHAT_API_KEY`, Variable `FACTCHAT_MODEL`을 배포 단계에서만 전달합니다. `PAN_PYTHON` Variable에는 PC에 설치된 Python 실행 파일 경로를, `PAN_RUNTIME_DIR` Variable에는 인증서와 프록시 설정을 보관할 폴더의 전체 경로를 지정합니다. Runner의 Docker Desktop을 실행해 둡니다.

새 컨테이너의 상태, 버전, 저장 볼륨과 촬영 목록을 확인한 뒤 Nginx를 전환합니다. 이전 컨테이너는 다음 배포까지 유지합니다. 전환 실패 시 이전 설정으로 복구하고 상태를 검사합니다. 실행 기록과 배포 전·중·후 요청 요약은 Actions Artifact와 Summary에 남습니다.

개발 규칙은 [AGENTS.md](AGENTS.md), 동작 설계는 [docs/design.md](docs/design.md)에 정리했습니다.
