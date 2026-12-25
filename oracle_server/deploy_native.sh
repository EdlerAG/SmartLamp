#!/usr/bin/env bash
# Файл: oracle_server/deploy_native.sh
set -e

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_NAME="$(whoami)"

echo "🚀 [1/4] Перевірка системних пакетів Python venv та ffmpeg..."
sudo apt-get update -qq
sudo apt-get install -y python3-venv python3-pip ffmpeg -qq

echo "📦 [2/4] Оновлення віртуального оточення .venv..."
cd "$APP_DIR"
python3 -m venv .venv
./.venv/bin/pip install --upgrade pip -q
./.venv/bin/pip install --no-cache-dir --compile -r requirements.txt
# Служба працює з PYTHONOPTIMIZE=1 і сама байткод не пише: готуємо його тут, тоді вона стартує за 4 с, а не за 11
./.venv/bin/python -O -m compileall -q .venv/lib app main.py || true

mkdir -p "$APP_DIR/storage/ota" "$APP_DIR/storage/stickers" "$APP_DIR/storage/sounds"

if [ ! -f .env ]; then
    cp .env.example .env
    echo "⚠️ Створено файл .env із шаблону. Відредагуй його: nano .env"
fi

echo "⚙️ [3/4] Налаштування фонової служби smartlamp.service (Sovereign Cloud, ліміт RAM: 360MB)..."
sudo tee /etc/systemd/system/smartlamp.service > /dev/null <<EOF
[Unit]
Description=SmartLamp Sovereign Cloud v8.0
After=network.target network-online.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
Environment="PYTHONOPTIMIZE=1"
Environment="PYTHONDONTWRITEBYTECODE=1"
Environment="OMP_NUM_THREADS=1"
Environment="OPENBLAS_NUM_THREADS=1"
Environment="MALLOC_TRIM_THRESHOLD_=65536"
Environment="MALLOC_ARENA_MAX=2"
MemoryHigh=240M
MemoryMax=360M
TimeoutStopSec=15
LimitNOFILE=4096
ExecStart=$APP_DIR/.venv/bin/uvicorn main:app --host 127.0.0.1 --port 8000 --loop uvloop --http httptools --proxy-headers --forwarded-allow-ips=127.0.0.1 --no-access-log --limit-concurrency 128
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

# Сумісність для magicbox.service
sudo ln -sf /etc/systemd/system/smartlamp.service /etc/systemd/system/magicbox.service

# Дозвіл для фонового самооновлення сервера ("OTA для Сервера") без паролю sudo (підтримка /bin та /usr/bin)
echo "$USER_NAME ALL=(ALL) NOPASSWD: /bin/systemctl restart smartlamp, /bin/systemctl restart magicbox, /bin/systemctl status smartlamp, /bin/systemctl status magicbox, /usr/bin/systemctl restart smartlamp, /usr/bin/systemctl restart magicbox, /usr/bin/systemctl status smartlamp, /usr/bin/systemctl status magicbox" | sudo tee /etc/sudoers.d/smartlamp > /dev/null
sudo chmod 0440 /etc/sudoers.d/smartlamp

# Безпека для Git операцій від імені процесу
git config --global --add safe.directory "$(cd "$APP_DIR/.." && pwd)" 2>/dev/null || true

echo "🔥 [4/4] Перезапуск служби smartlamp..."
sudo systemctl daemon-reload
sudo systemctl enable smartlamp
sudo systemctl restart smartlamp

echo "✅ SmartLamp Sovereign Cloud v8.0 запущено! Перевірка статусу:"
sudo systemctl status smartlamp --no-pager