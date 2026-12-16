---
rodzaj: ustawienie
cel: projekt
dlaczego: Agent często czyta stan panelu podglądu i artefaktów, a te narzędzia niczego nie zmieniają, więc pytanie o zgodę tylko przerywa pracę.
---

Do `.claude/settings.json` projektu, `permissions.allow` (z `/fewer-permission-prompts`, 2026-12-16, 50 ostatnich sesji):

```json
{
  "permissions": {
    "allow": [
      "mcp__Claude_Browser__find",
      "mcp__Claude_Browser__read_console_messages",
      "mcp__Claude_Browser__tabs_context",
      "mcp__claude-artifacts__get_artifact",
      "mcp__claude-artifacts__read_artifact",
      "mcp__Claude_Browser__preview_logs"
    ]
  }
}
```
