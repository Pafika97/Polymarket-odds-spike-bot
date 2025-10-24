# Polymarket Odds Spike Bot (Telegram)

Бот мониторит рынки Polymarket и присылает в Telegram сообщение,
когда вероятность (процентная котировка) по **любому** исходу резко меняется
на заданное количество процентных пунктов за короткое окно времени.

## Как это работает
- Берём список рынков из CLOB API (`/markets`), собираем `token_id` для каждого исхода.
- Запрашиваем **цены покупки/продажи** по каждому `token_id` через `/prices`.
- Считаем mid-цену = (BUY + SELL) / 2  → это и есть оценка вероятности (в долях 0..1).
- Сохраняем срезы цен в локальную БД SQLite и сравниваем текущую mid с ценой ~`WINDOW_MIN` минут назад.
- Если модуль изменения ≥ `THRESHOLD_PCT` (в **п.п.**), отправляем сигнал в Telegram.
- Игнорируем неликвидные книги по фильтру на спред `MINIMUM_TRADEABLE_SPREAD_BPS`
  (например, >200 б.п. = >2%).

## Быстрый старт
1) Установите Python 3.9+.
2) Скачайте zip (см. ниже), распакуйте, зайдите в папку:
```bash
pip install -r requirements.txt
```
3) Создайте бота в @BotFather, получите токен и узнайте `chat_id`.
4) Скопируйте `.env.example` → `.env` и заполните значения:
```ini
TELEGRAM_BOT_TOKEN=1234567890:YOUR_TOKEN_HERE
TELEGRAM_CHAT_ID=-1001234567890
POLL_INTERVAL_SEC=15
THRESHOLD_PCT=5.0
WINDOW_MIN=5
ONLY_ACTIVE_MARKETS=true
MINIMUM_TRADEABLE_SPREAD_BPS=200
MAX_MARKETS=0
```
5) Запустите:
```bash
python bot.py
```

Сообщение в Telegram выглядит так:
> ⚡️ РЕЗКИЙ СДВИГ КОТИРОВОК (⬆️ +6.20 п.п.)  
> **Will BTC close above $100k in 2025?**  
> Исход: **Yes**  
> От 41.20% до 47.40% за ~5 мин  
> Спред: 85 б.п.  
> [Открыть на Polymarket](https://polymarket.com/market/<slug>)

## Полезные настройки
- `THRESHOLD_PCT` — порог триггера в п.п. (например, 3.0 = скачок ≥3 п.п.).
- `WINDOW_MIN` — окно сравнения. Чем меньше, тем более «резкие» движения ловим.
- `MINIMUM_TRADEABLE_SPREAD_BPS` — отбраковка неликвидных книг. Поставьте 0, чтобы отключить фильтр.
- `MAX_MARKETS` — если у вас ограниченный сервер/канал, можно ограничить число рынков.

## Ссылки на официальные эндпоинты
- Список рынков: `GET /markets` на `https://clob.polymarket.com` (см. *Get Markets*).
- Цены: `POST /prices` и `GET /price` (см. *Get Price(s)*).

Документация Polymarket: *Endpoints*, *Get Markets*, *Get Price(s)*, *WebSocket → Market Channel*
(если захотите перейти на push-модель).

## Автозапуск (systemd, Linux)
```ini
[Unit]
Description=Polymarket Odds Spike Bot
After=network.target

[Service]
WorkingDirectory=/opt/polymarket_odds_spike_bot
ExecStart=/usr/bin/python /opt/polymarket_odds_spike_bot/bot.py
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

## Лицензия
MIT.
