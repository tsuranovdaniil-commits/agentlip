# Образ Playwright уже содержит браузеры и системные зависимости к ним.
FROM mcr.microsoft.com/playwright/python:v1.49.0-jammy

# x11vnc + noVNC нужны, чтобы пользователь ВИДЕЛ работу агента в браузере
# и мог вмешаться: ввести пароль, пройти двухфакторную проверку, подтвердить
# отправку формы. Без этого автоматизация в ГИС недопустима.
USER root
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        x11vnc novnc websockify xvfb \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ /app/browser/
COPY start.sh /app/start.sh
RUN chmod +x /app/start.sh

# Профиль браузера, сценарии RPA и снимки экрана.
VOLUME ["/data"]

EXPOSE 8000 6080

CMD ["/app/start.sh"]
