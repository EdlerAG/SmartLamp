"""Факти для MCP-сервера. Кожна технологія має проєкт, у коді якого вона справді є.

Дописуй сюди лише те, що можна показати в репозиторії. id проєкту збігається з якорем на сторінці.
"""

PROJECTS = {
    "smartlamp": {
        "name": ("SmartLamp", "SmartLamp"), "dates": "2026-10 – present", "link": "https://lampa.edler.pp.ua/about",
        "tech": "C++, ESP32-S3, Python, FastAPI, SQLite, WebSocket",
        "text": ("A handmade lamp with a round 240×240 screen, sound and climate sensors. C++ firmware, a FastAPI server that connects it to Spotify, Google Calendar and Telegram, a web app, and signed over-the-air updates with automatic rollback. More than 190 automated tests.",
                 "Саморобна лампа з круглим екраном 240×240, звуком і датчиками клімату. Прошивка на C++, сервер на FastAPI, який поєднує її зі Spotify, Google Календарем і Telegram, вебстудія та підписані оновлення з поверненням попередньої версії після збою. Понад 190 автотестів.")},
    "hems": {
        "name": ("HEMS, Bachelor's thesis", "HEMS, бакалаврська робота"), "dates": "2026-01 – 2026-06", "link": "https://github.com/EdlerAG/dyplom-hems-sac", "path": "hems/",
        "tech": "Python, PyTorch, Soft Actor-Critic, Bi-LSTM, NumPy, pandas",
        "text": ("A reinforcement learning agent that manages energy in a simulated home with solar panels, a 10 kWh battery, an electric car and random power outages. Over 1,968 simulated weeks its average score rose from −40 to −14.",
                 "Агент із навчанням з підкріпленням керує енергією в моделі дому із сонячними панелями, батареєю на 10 кВт·год, електромобілем і випадковими відключеннями. За 1968 симуляцій по тижню середня оцінка зросла з −40 до −14.")},
    "iron": {
        "name": ("Soldering iron firmware", "Прошивка паяльника"), "dates": "2026-12", "link": "https://github.com/EdlerAG/hs02a-obikhod",
        "tech": "C, ARM Cortex-M4",
        "text": ("New screens, fonts and a Ukrainian menu inside the factory firmware of an FNIRSI HS-02A soldering iron. The heating and protection code is untouched.",
                 "Нові екрани, шрифти й українське меню в заводській прошивці паяльника FNIRSI HS-02A. Код нагріву й захисту не змінено.")},
    "quantcore": {
        "name": ("QuantCore", "QuantCore"), "dates": "2026-11 – present", "link": "https://github.com/EdlerAG/trading_agent",
        "tech": "Python, asyncio, Binance futures API, scikit-learn, SQLite, systemd",
        "text": ("A service that executes orders on a Binance demo account around the clock: checks price freshness, restores missing stop orders, halts after a 5% daily loss. 50 tests in GitHub Actions. The money is not real, the strategies are private.",
                 "Сервіс цілодобово виконує заявки на демо-рахунку Binance: перевіряє свіжість цін, повертає зниклі стоп-заявки, зупиняється після втрати 5% за день. 50 тестів у GitHub Actions. Гроші несправжні, самі стратегії закриті.")},
    "storage": {
        "name": ("Distributed key-value store", "Розподілене сховище"), "dates": "2026-11", "link": "https://github.com/EdlerAG/CTS-KPI", "path": "storage/",
        "tech": "Python, FastAPI, Docker, Prometheus, Grafana",
        "text": ("Two shards with three replicas each, consistent hashing, quorum writes and reads, catching up after a failure. A new shard moves 36% of 10,000 keys instead of 66%. If a leader fails, only reading works.",
                 "Дві частини по три копії, узгоджене хешування, кворумний запис і читання, наздоганяння після збою. Нова частина переносить 36% із 10 000 ключів замість 66%. Якщо впаде головний вузол, працює лише читання.")},
    "soa": {
        "name": ("Microservices", "Мікросервіси"), "dates": "2026-11 – 2026-12", "link": "https://github.com/EdlerAG/SOA", "at": "more",
        "tech": "FastAPI, RabbitMQ, Consul, Keycloak, Nginx, Docker, MCP",
        "text": ("University work: four services behind one gateway with message queues, sign-in and an MCP server for AI agents.",
                 "Навчальна робота: чотири сервіси за одним входом, черги повідомлень, авторизація та MCP-сервер для ШІ-агентів.")},
    "telegram": {
        "name": ("Telegram assistant", "Telegram-помічник"), "dates": "2026-02", "link": "https://github.com/EdlerAG/my_bot_telegramR", "at": "more",
        "tech": "Python, aiogram, SQLite, Groq",
        "text": ("Notes, reminders, weather, voice messages and short summaries of YouTube videos. Runs on a private server.",
                 "Нотатки, нагадування, погода, голосові повідомлення й короткий переказ відео з YouTube. Працює на власному сервері.")},
    "booking": {
        "name": ("Room booking", "Бронювання залів"), "dates": "2026-08", "link": "https://github.com/EdlerAG/testove_abp", "at": "more",
        "tech": "FastAPI, SQLAlchemy, SQLite",
        "text": ("A test task: an API that prevents double booking and counts the price by the minute.",
                 "Тестове завдання: API, яке не дає забронювати зал двічі й рахує ціну похвилинно.")},
    "site": {
        "name": ("This website and its MCP server", "Цей сайт і його MCP-сервер"), "dates": "2026-12", "link": "https://github.com/EdlerAG/SmartLamp/tree/main/site", "at": "match",
        "tech": "JavaScript, HTML, CSS, Python, MCP, Caddy, systemd",
        "text": ("A portfolio without frameworks. The MCP server uses only the Python standard library and starts when somebody calls it.",
                 "Портфоліо без фреймворків. MCP-сервер написано на самій стандартній бібліотеці Python, він запускається, коли до нього звертаються.")},
}

# Назва, що шукати (регулярний вираз), де це є. Вираз із (?-i:…) зважає на великі літери.
HAVE = [
    ("Python", r"python|пайтон|питон", "smartlamp hems quantcore"),
    ("C++", r"c\+\+|с\+\+|cpp", "smartlamp"),
    ("C", r"(?-i:C)(?=\s*(?:,|/|;|\band\b|\bor\b|та\b|або\b|programming|language))|embedded c|мов[аиу] c", "iron"),
    ("JavaScript", r"javascript|(?-i:JS)|es6", "site smartlamp"),
    ("HTML / CSS", r"html5?|css3?", "site smartlamp"),
    ("SQL", r"sql|sqlite", "smartlamp quantcore telegram"),
    ("FastAPI", r"fast ?api", "smartlamp storage soa booking"),
    ("SQLAlchemy", r"sqlalchemy", "booking"),
    ("Pydantic", r"pydantic", "storage soa booking"),
    ("REST API", r"(?-i:REST)(?:ful)?|rest[ -]?api|http api", "smartlamp storage soa booking"),
    ("WebSocket", r"web ?sockets?", "smartlamp quantcore"),
    ("asyncio", r"asyncio|async(?:/await)?|асинхронн\w*|asynchronous", "quantcore storage smartlamp"),
    ("RabbitMQ", r"rabbit ?mq|amqp", "soa"),
    ("message queues", r"message (?:queue|broker)s?|черг\w* повідомлень|брокер\w* повідомлень", "soa"),
    ("microservices", r"micro-?services?|мікросервіс\w*", "soa"),
    ("Consul", r"consul", "soa"),
    ("Keycloak", r"keycloak", "soa"),
    ("OAuth / JWT", r"oauth ?2?(?:\.0)?|jwt|openid", "smartlamp soa"),
    ("distributed systems", r"distributed systems?|розподілен\w* систем\w*", "storage"),
    ("Docker", r"docker(?:[- ]compose)?|контейнеризаці\w*|containeri[sz]ation", "storage soa"),
    ("Nginx", r"nginx", "soa"),
    ("Linux", r"linux|ubuntu|debian|unix", "smartlamp quantcore site"),
    ("Bash", r"bash|shell script\w*", "quantcore"),
    ("Git", r"git|github|gitlab(?! ?ci)", "smartlamp hems quantcore storage"),
    ("GitHub Actions, CI", r"ci ?/ ?cd|github actions|continuous integration", "quantcore storage"),
    ("Prometheus", r"prometheus", "storage soa"),
    ("Grafana", r"grafana", "storage soa"),
    ("automated tests", r"pytest|unit[- ]?test\w*|юніт-?тест\w*|автотест\w*|automated test\w*|unittest", "smartlamp quantcore storage"),
    ("PyTorch", r"py ?torch", "hems"),
    ("machine learning", r"machine learning|(?-i:ML)|машинн\w* навчанн\w*", "hems quantcore"),
    ("deep learning", r"deep learning|(?-i:DL)|neural networks?|глибок\w* навчанн\w*|нейронн\w* мереж\w*|нейромереж\w*", "hems"),
    ("reinforcement learning", r"reinforcement learning|(?-i:RL)|навчанн\w* з підкріпленням", "hems"),
    ("time series", r"time[- ]series|forecasting|часов\w* ряд\w*|прогнозуванн\w*|lstm|rnn", "hems"),
    ("scikit-learn", r"scikit[- ]?learn|sklearn", "quantcore"),
    ("NumPy", r"numpy", "hems quantcore"),
    ("pandas", r"pandas", "hems quantcore"),
    ("Matplotlib", r"matplotlib|data visuali[sz]ation|візуалізаці\w* даних", "hems"),
    ("language model APIs", r"(?-i:LLMs?)|large language models?|мовн\w* модел\w*|openai|chatgpt|groq|generative ai|gen ?ai", "telegram soa"),
    ("AI agents, MCP", r"(?-i:MCP)|model context protocol|ai[- ]agents?|шi-?агент\w*|ші-?агент\w*|function calling|tool calling", "site soa"),
    ("Telegram bots", r"aiogram|telegram[- ]?(?:bot|бот)\w*|chat-?bots?|чат-?бот\w*", "telegram smartlamp"),
    ("ESP32", r"esp-?32|esp-?idf|esp8266", "smartlamp"),
    ("Arduino", r"arduino|platformio", "smartlamp"),
    ("FreeRTOS", r"free ?rtos|(?-i:RTOS)", "smartlamp"),
    ("embedded systems", r"embedded|firmware|microcontrollers?|прошивк\w*|мікроконтролер\w*|вбудован\w*|(?-i:IoT)", "smartlamp iron"),
    ("ARM Cortex-M", r"(?-i:ARM)(?: cortex[- ]?m?\d*)?|cortex", "iron"),
    ("soldering, hardware", r"solder\w*|паянн\w*|паяти", "smartlamp"),
]

UK = {
    "message queues": "черги повідомлень", "microservices": "мікросервіси", "distributed systems": "розподілені системи", "automated tests": "автотести",
    "machine learning": "машинне навчання", "deep learning": "глибоке навчання", "reinforcement learning": "навчання з підкріпленням", "time series": "часові ряди",
    "language model APIs": "API мовних моделей", "AI agents, MCP": "ШІ-агенти, MCP", "Telegram bots": "Telegram-боти", "embedded systems": "вбудовані системи",
    "soldering, hardware": "паяння, залізо",
}

# Часте у вакансіях, чого в проєктах ще не було. Сказати про це чесніше, ніж промовчати.
LACK = [
    ("Kubernetes", r"kubernetes|k8s|helm"), ("AWS", r"aws|amazon web services"), ("Azure", r"azure"),
    ("Google Cloud", r"gcp|google cloud(?: platform)?"), ("Terraform", r"terraform"), ("Ansible", r"ansible"),
    ("Jenkins", r"jenkins"), ("GitLab CI", r"gitlab ?ci"), ("Django", r"django|drf"), ("Flask", r"flask"),
    ("PostgreSQL", r"postgre(?:s|sql)"), ("MySQL", r"mysql|mariadb"), ("MongoDB", r"mongo ?db"), ("Redis", r"redis"),
    ("Elasticsearch", r"elastic ?search|opensearch"), ("ClickHouse", r"clickhouse"), ("Kafka", r"kafka"), ("Celery", r"celery"),
    ("GraphQL", r"graphql"), ("gRPC", r"grpc"), ("React", r"(?-i:React)(?:\.?js)?|(?-i:Next)\.?js"), ("Vue", r"vue(?:\.?js)?"),
    ("Angular", r"angular"), ("TypeScript", r"typescript"), ("Node.js", r"node\.?js"), ("Java", r"java"), ("Kotlin", r"kotlin"),
    ("Swift", r"(?-i:Swift)(?:ui)?"), ("C# / .NET", r"c#|\.net|asp\.net"), ("Go", r"golang|(?-i:Go)(?=\s*(?:[,/;)]|developer|$))"),
    ("Rust", r"(?-i:Rust)"), ("PHP", r"php|laravel"), ("Ruby", r"(?-i:Ruby)|rails"), ("Scala", r"(?-i:Scala)"),
    ("Spark", r"(?-i:Spark)|pyspark"), ("Airflow", r"airflow"), ("Snowflake", r"(?-i:Snowflake)"), ("dbt", r"dbt"),
    ("Power BI", r"power ?bi"), ("Tableau", r"(?-i:Tableau)"), ("TensorFlow", r"tensorflow|keras"), ("OpenCV", r"opencv|computer vision|комп'ютерн\w* зір"),
    ("Hugging Face", r"hugging ?face|transformers"), ("LangChain", r"lang ?(?:chain|graph)|llama ?index"), ("RAG", r"(?-i:RAG)|vector (?:db|databases?)"),
    ("MLflow", r"ml ?flow|kubeflow|ml ?ops"), ("Selenium", r"selenium|playwright|cypress"), ("STM32", r"stm-?32"), ("Verilog", r"verilog|vhdl|fpga"), ("Qt", r"(?-i:Qt)|pyqt"),
]
