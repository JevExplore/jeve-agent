# jeve-rag: 현업 검색 방식(Hybrid RAG) 비교 서비스. reranker 없이 빌드 (팀 클러스터에 GPU 없음)
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp \
    RAG_STORE_BACKEND=pgvector
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
# runAsNonRoot라 숫자 UID로 둠
USER 10001:10001
EXPOSE 8100
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100"]
