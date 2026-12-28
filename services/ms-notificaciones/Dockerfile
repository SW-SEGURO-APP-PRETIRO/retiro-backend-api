FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg unixodbc \
    && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
    && curl -fsSL https://packages.microsoft.com/config/debian/12/prod.list -o /etc/apt/sources.list.d/mssql-release.list \
    && apt-get update \
    && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Sin esto, los workers (consumir_notificaciones, consumir_alertas) no vuelcan su
# salida a stdout hasta que el buffer se llena: `docker logs` se ve vacio aunque
# el worker si este trabajando.
ENV PYTHONUNBUFFERED=1

COPY services/ms-notificaciones/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY shared/ ./shared/
RUN chmod +x /app/shared/docker-entrypoint.sh
COPY services/ms-notificaciones/ ./

EXPOSE 8000
ENTRYPOINT ["/app/shared/docker-entrypoint.sh"]
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
