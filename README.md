# Калибраторы K3D для OrcaSlicer

[English](README.en.md)

Набор калибраторов по методикам [K3D](https://k3d.tech/) для OrcaSlicer. В слайсере плагин добавляет одну вкладку **K3D Calibrators**. Сейчас в ней показывается только Max Flowrate; остальные калибраторы входят в wheel, но скрыты. Найти калибратор можно и через поиск Orca по клавише **Пробел**.

| Калибратор | Возможности |
| --- | --- |
| [Max Flowrate](plugins/max-flowrate/README.md) | Генерирует тест максимального объёмного расхода для Klipper, Marlin и RepRapFirmware. Подтягивает настройки Orca, показывает источники значений и принимает ручные переопределения. |
| [Pressure Advance](plugins/pressure-advance/README.md) | Генерирует башню Pressure Advance с отдельными режимами сглаживания, ускорения и расхода. |
| [Откаты](plugins/retraction/README.md) | Строит две башенки для проверки длины и скорости отката в обычном и усложнённом режиме. |
| [Точность печати](plugins/accuracy/README.md) | Рассчитывает масштаб X/Y и поправку контура по замерам K3D v8. Сохраняет проверочные замеры, применяет поправки к копии проекта и предупреждает о расхождениях. |

## Установка

Для сборки из исходников нужен Python 3.11 или новее. Соберите wheel из корня репозитория.

~~~powershell
python tools/build_wheel.py plugins/k3d-calibrators
~~~

Сборщик выведет путь к файлу .whl в **build/wheels/k3d-calibrators/**. В OrcaSlicer 2.5.2 откройте **Файл → Плагины → Установить локальный плагин**, выберите этот файл и активируйте **k3d-calibrators**. В менеджере плагинов можно включать отдельные вкладки.

Для передачи тестировщику достаточно файла .whl. Для обновления своей установки из исходников используйте [команду сборки и обновления](docs/README.md#сборка-и-обновление-в-локальной-orca).

На Windows калибраторы расхода, Pressure Advance и откатов открывают сгенерированный G-code в Preview. Калибратор точности добавляет STL в пустой проект и применяет поправки через копию 3MF. Если автоматическое открытие недоступно, плагин показывает путь к файлу.

## Структура и разработка

| Каталог | Содержимое |
| --- | --- |
| [plugins/k3d-calibrators](plugins/k3d-calibrators) | Общий wheel, регистрация страниц и роутер |
| [plugins/max-flowrate](plugins/max-flowrate) | Расчёт образцов, привязка полей к профилям и генератор Max Flowrate |
| [plugins/pressure-advance](plugins/pressure-advance) | Башня Pressure Advance, режимы по граням и таблица сегментов |
| [plugins/retraction](plugins/retraction) | Башенки откатов и таблица длины и скорости по сегментам |
| [plugins/accuracy](plugins/accuracy) | Замеры, формулы K3D v3.0, история и поправки в копии 3MF |
| [plugins/common](plugins/common) | Форма WebView, профили, перевод, геометрия, команды прошивок и Preview |
| [docs](docs/README.md) | Устройство пакетов, тесты и сборка справки pdoc |
| [tools](tools) | Сборка wheel и API-документации |

[Соглашения для добавления калибраторов](CALIBRATOR_CONVENTIONS.md)

## Лицензия и авторство

Плагин распространяется по [GPL-3.0](LICENSE). Max Flowrate основан на [калибраторе K3D](https://k3d.tech/calibrations/max_flowrate/calibrator/) Дмитрия Соркина, Kekht и YTKAB0BP. Pressure Advance основан на [калибраторе K3D v2.8](https://k3d.tech/calibrations/la/calibrator/) тех же авторов и alex1989. Калибратор откатов перенесён из [k3d_rct](https://github.com/dmitry-sorkin/k3d_rct). [Исходники сайта K3D](https://github.com/dmitry-sorkin/k3d-site)
