FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY sourcing_demo ./sourcing_demo
COPY static ./static
COPY data ./data
COPY SupplyGuard_Alternate_Suppliers/data ./SupplyGuard_Alternate_Suppliers/data
COPY SupplyGuard_Alternate_Suppliers/evaluation_results ./SupplyGuard_Alternate_Suppliers/evaluation_results

EXPOSE 8080
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
