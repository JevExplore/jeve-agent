# jeve-agent (`jeve-rag`)

현업 검색 방식(Hybrid RAG) 비교 서비스 `jeve-rag`를 배포하는 저장소. 관련 작업은 `JevExplore/jeve-jev#83`에서 관리함.

## 저장소 이름을 `jeve-agent`로 유지하는 이유

- EKS 배포용 GitHub OIDC 신뢰 정책이 사전에 등록된 6개 저장소의 `main` 브랜치에만 허용됨
- 저장소 이름을 `jeve-rag`로 바꾸거나 새 저장소를 만들면 OIDC subject가 달라져 배포 권한을 받을 수 없음
- 일회성 비교용 배포라 저장소 이름은 `jeve-agent`를 유지하고, 쿠버네티스 리소스(Deployment, Service, ConfigMap) 이름만 `jeve-rag`로 둠
- 클러스터 내부 호출 주소는 `http://jeve-rag:8100`

## 코드 및 배포 구조

- 서비스 코드(`rag_baseline`, `Dockerfile`)는 정규화 파트에서 이전 예정
- 코드 이전 시 `Dockerfile`에 숫자 UID를 지정할 것(예: `USER 10001:10001`). `runAsNonRoot: true`라 `USER app`처럼 이름만 두면 kubelet이 비루트 여부를 확인하지 못해 컨테이너 시작을 거부함
- `Dockerfile`이 없는 상태에서는 `deploy.yml`이 빌드·배포를 건너뛰도록 가드해 둠
- 이미지 태그: `rag-<commit_sha>-<run_id>-<run_attempt>`
- 컨테이너 시작 시 `initContainer`(`fetch-raw`)가 S3 `n_data/n_raw/` 원천 파일만 `/data/n_raw`에 동기화하고, 앱 컨테이너는 읽기 전용으로 마운트함
- 팀 CPU limits 쿼터(8코어) 여유를 맞추기 위해 `replicas: 1`, `strategy: Recreate`, `requests: 200m / 512Mi`, `limits: 500m / 1Gi`로 설정함

## 배포 전 필요한 설정

1. GitHub 저장소 변수(Settings -> Variables -> Actions): `AWS_ROLE_ARN`
2. EKS(`p2-3`) 기존 리소스: `s3-access` ServiceAccount, `s3-config` ConfigMap, `app-secrets` Secret(`OPENAI_API_KEY`, `INTERNAL_API_TOKEN`)
3. EKS(`p2-3`) 신규 Secret: `rag-rds`(`PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`, `PGSSLMODE=require`)
4. RDS: `rag` 스키마 및 전용 계정(`p23_rag_app`, `CONNECTION LIMIT 5`, `search_path = rag, public`)