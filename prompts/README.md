# LLM prompts

Every instruction the backend gives a language model lives here, one file per purpose.
No prompt text is written in the Python code. Edit a file and the change applies to the
next message; you don't need to restart the server.

## How the files work

- **Header:** each file starts with a `<!-- ... -->` block saying what the prompt is for,
  where it is used and which placeholders it takes. That block is removed before the
  prompt is sent.
- **Placeholders:** `{{name}}` markers are filled in by the code (`app/core/prompts.py`).
  Every marker must get a value, and every value must have a marker, so a typo is
  reported instead of being sent to the model.
- **Startup check:** the server renders all prompts when it starts, so a missing file or a
  broken placeholder stops it with a clear message.

| File | Used for |
|---|---|
| `chat_assistant.md` | Main system prompt of the in-app chatbot: golden rules, school data, style |
| `chat_conversation_style.md` | How it collects information in every task: one question at a time, corrections, summary |
| `chat_fees_and_payments.md` | Fees, payment plans and recording payments (admins only) |
| `chat_platform_scope.md` | Keeps the chatbot to this platform only: how it judges a request, when it declines |
| `platform_overview.md` | Facts about the app's pages, for "how do I ..." questions. Update it when pages change |
| `chat_role_admin.md` | Extra rules for administrators (inserted into the main prompt) |
| `chat_role_teacher.md` | Extra rules for teachers (inserted into the main prompt) |
| `parent_email_writing.md` | How to write custom emails to parents (admins only) |
| `chat_history_summary.md` | Summarises the older part of a long chat, so it is not forgotten |
| `chat_earlier_conversation.md` | Gives that summary back to the model with the next messages |
| `chat_tool_limit_reached.md` | Sent when the model has used all its tool rounds for one reply |
| `chat_write_pending_note.md` | Added to a write tool's result: nothing changes until Confirm |
| `mcp_server_instructions.md` | Instructions the School MCP server gives connecting AI clients |
| `mcp_write_tool_note.md` | Appended to every write tool's description over MCP |
| `mcp_write_pending_note.md` | Added to a write tool's result over MCP |
| `email_mcp_server_instructions.md` | Instructions of the standalone Email MCP server |

Tool descriptions (what each tool does and what its arguments mean) stay in
`app/ai/tools/definitions.py`, next to the argument models they describe.
