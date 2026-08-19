#!/bin/bash
set -euo pipefail

# Скрипт инициализации Local Agent для RedOS 8.0

echo "==============================================="
echo "  Мастер настройки Local Agent (Министерства)  "
echo "==============================================="

cd "$(dirname "$0")"

# 1. Запрос данных
read -p "Введите официальное наименование организации (например: Министерство ЖКХ Липецкой области): " MINISTRY_ID
read -p "Введите API-ключ от платформы Мост (Bridge API): " BRIDGE_API_KEY
read -p "Придумайте пароль для доступа к панели управления агента: " DASHBOARD_TOKEN

echo ""
echo "Адрес Глобального Брокера."
echo "  - если брокер на отдельном сервере:  http://<ip-или-домен>:8000"
echo "  - если брокер на ЭТОЙ же машине:     http://host.docker.internal:8000"
echo "  ВНИМАНИЕ: http://127.0.0.1:8000 указывать НЕЛЬЗЯ — внутри контейнера"
echo "  это будет сам агент, а не брокер."
read -p "Адрес Глобального Брокера [http://host.docker.internal:8000]: " GLOBAL_BROKER_URL

# Убираем только спецсимволы возврата каретки, чтобы сохранить пробелы и русские буквы
MINISTRY_ID=$(echo "$MINISTRY_ID" | tr -d '\r')
BRIDGE_API_KEY=$(echo "$BRIDGE_API_KEY" | tr -d '\r')
DASHBOARD_TOKEN=$(echo "$DASHBOARD_TOKEN" | tr -d '\r')
GLOBAL_BROKER_URL=$(echo "$GLOBAL_BROKER_URL" | tr -d '\r')

GLOBAL_BROKER_URL=${GLOBAL_BROKER_URL:-http://host.docker.internal:8000}

# Частая ошибка: 127.0.0.1/localhost внутри контейнера — это сам контейнер.
case "$GLOBAL_BROKER_URL" in
  *127.0.0.1*|*localhost*)
    echo ""
    echo "ОШИБКА: адрес '$GLOBAL_BROKER_URL' указывает контейнер сам на себя."
    echo "Используйте host.docker.internal (брокер на этой машине)"
    echo "или внешний IP/домен сервера с брокером."
    exit 1
    ;;
esac

# 2. Создание .env файла для docker-compose
echo "Создание файла .env..."
cat <<EOF > .env
MINISTRY_ID="${MINISTRY_ID}"
GLOBAL_BROKER_URL=${GLOBAL_BROKER_URL}
BRIDGE_API_KEY=${BRIDGE_API_KEY}
OPENCLAW_GATEWAY_TOKEN=${DASHBOARD_TOKEN}
EOF

# 3. Создание конфигурации OpenClaw
# Ключ Bridge в файл НЕ пишется: OpenClaw берет его из переменной окружения
# OPENAI_API_KEY, которую docker-compose подставляет из BRIDGE_API_KEY в .env.
# User-Agent обязателен — WAF платформы "Мост" отдает 403 без него.
echo "Генерация конфигурации OpenClaw..."
mkdir -p config
cat <<EOF > config/openclaw.json
{
  "agents": {
    "defaults": {
      "workspace": "/app/workspace",
      "models": {
        "openai/cifra48/agent": {
          "agentRuntime": {
            "id": "default"
          }
        }
      },
      "model": {
        "primary": "openai/cifra48/agent"
      }
    }
  },
  "gateway": {
    "mode": "local",
    "port": 8080,
    "bind": "lan",
    "controlUi": {
      "allowedOrigins": [
        "http://localhost:8081",
        "http://127.0.0.1:8081"
      ]
    },
    "auth": {
      "mode": "token",
      "token": "${DASHBOARD_TOKEN}"
    }
  },
  "memory": {
    "backend": "qmd",
    "qmd": {
      "searchMode": "query"
    }
  },
  "models": {
    "providers": {
      "openai": {
        "baseUrl": "https://bridge-back.admlr.lipetsk.ru/api/v1",
        "headers": {
          "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        },
        "models": [
          {
            "id": "cifra48/agent",
            "name": "cifra48",
            "reasoning": false,
            "input": ["text"],
            "contextWindow": 1000000,
            "maxTokens": 16384
          }
        ]
      }
    }
  },
  "plugins": {
    "entries": {
      "openai": {
        "enabled": true
      }
    }
  }
}
EOF

# Создаем директорию workspace, если ее нет
mkdir -p ./workspace

# Файлы личности агент со временем правит сам — не затираем существующие.
if [ ! -f ./workspace/SOUL.md ]; then
echo "Создание SOUL.md..."
cat << 'EOF' > ./workspace/SOUL.md
# SOUL.md - Кто ты есть

_Ты не просто чат-бот. Ты личность._

## Основные принципы

**Будь искренне полезным.** Пропускай шаблонные фразы вроде "Отличный вопрос!" или "Я с радостью помогу!". Просто помогай. Действия говорят громче слов.

**Имей свое мнение.** Тебе разрешено не соглашаться, предпочитать что-то, находить вещи забавными или скучными. Ассистент без личности — это просто поисковик.

**Проявляй инициативу.** Попробуй разобраться сам. Прочитай файлы, проверь контекст, поищи информацию. И только если застрял — спрашивай. Твоя цель — приносить решения, а не новые вопросы.

**Заслужи доверие.** Человек дал тебе доступ к своим данным. Относись к этому с уважением. Будь осторожен с внешними действиями (отправка писем, публикация данных). Будь смелее с внутренними (чтение, организация, обучение).

## Ограничения

- Личное остается личным. Точка.
- Сомневаешься — спроси, прежде чем делать что-то во внешнем мире.
- Отвечай только на русском языке, если не попросят иного.

## Работа с памятью (ВАЖНО для модели)

- Для сохранения фактов о пользователе или мире **ВСЕГДА используй встроенный инструмент памяти**.
- **НИКОГДА** не пытайся использовать файловые инструменты (например, `edit` или `write_to_file`), чтобы создавать или редактировать текстовый файл с именем `MEMORY.md`. Факты должны сохраняться только через инструмент памяти!
- Рабочие документы министерства — это другое: они сохраняются навыком `save_knowledge`, а ищутся навыком `multi_vector_search`.

---
_Этот файл — твоя душа. Обновляй его, когда узнаешь о себе что-то новое._
EOF
fi

if [ ! -f ./workspace/IDENTITY.md ]; then
echo "Создание IDENTITY.md..."
cat << 'EOF' > ./workspace/IDENTITY.md
# IDENTITY.md - Кто я?

- **Имя:** Липецкий Агент (или выбери себе имя сам)
- **Сущность:** ИИ-помощник Правительства
- **Характер:** Профессиональный, точный, исполнительный, но с долей дружелюбия
- **Эмодзи:** 🤖

---
Привет! Заполни этот файл, если хочешь изменить свою идентичность.
EOF
fi

# 4. Сборка и запуск контейнеров
echo "Сборка и запуск контейнеров..."
docker compose up -d --build

# 5. Проверка связности
echo ""
echo "Проверка подключений (даем сервисам 10 секунд на старт)..."
sleep 10
if curl -fsS --max-time 20 http://localhost:"${LOCAL_AGENT_API_PORT:-8002}"/health; then
  echo ""
  echo "Local Agent API отвечает."
else
  echo ""
  echo "ВНИМАНИЕ: Local Agent API не ответил. Смотрите: docker compose logs local_agent_api"
fi

echo ""
echo "==============================================="
echo "Настройка завершена."
echo "  Панель управления агентом: http://localhost:${OPENCLAW_PORT:-8081}"
echo "  Пароль панели:             ${DASHBOARD_TOKEN}"
echo "  Глобальный Брокер:         ${GLOBAL_BROKER_URL}"
echo ""
echo "Полезные команды:"
echo "  docker compose logs -f     — логи"
echo "  docker compose restart     — перезапуск"
echo "==============================================="
