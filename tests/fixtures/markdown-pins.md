---
id: markdown-pins-test
status: agreed
owner_notes: |
  Первая строка примечания,
  вторая строка примечания.
tests:
- tests/fixtures/markdown-pins.md
- tests/browser/markdown-pins.cjs
---

## 1. Введение

Текст введения.

## 2. Требования

![Схема стенда](data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7)

| Параметр | Есть |
| --- | --- |
| RS-485 | Нет |

| Параметр | Есть |
| --- | --- |
| Ethernet | Нет |

```mermaid
flowchart LR
  A[Вход] --> B[Выход]
```

```text
После схемы
```

```mermaid
flowchart LR
  A[Модуль (RS-485)] --> B
```

## 3. Широкая таблица

| Первый столбец | Второй столбец | Третий столбец | Четвёртый столбец | Пятый столбец | Шестой столбец | Седьмой столбец | Восьмой столбец |
| --- | --- | --- | --- | --- | --- | --- | --- |
| значение | значение | значение | значение | значение | значение | значение | последнее |
