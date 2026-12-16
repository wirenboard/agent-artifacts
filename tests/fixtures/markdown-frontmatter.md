---
id: markdown-frontmatter-test
title: Markdown metadata test
status: agreed
area: META
artifact:
  section: Test
  title: Markdown metadata test
owner_notes: "Проверяем статус, ID и текст примечания."
tests:
  - tests/fixtures/markdown-frontmatter.md
---

# Проверка отображения front matter

Служебные поля отображаются отдельным блоком, а текст документа начинается здесь.

## Схема процесса

```mermaid
flowchart LR
  A[Front matter] --> B[Document body]
```

## Последовательность

```mermaid
sequenceDiagram
  actor Reader as Читатель
  participant Renderer as Рендерер
  Reader->>Renderer: Markdown
  Renderer-->>Reader: Metadata
```
