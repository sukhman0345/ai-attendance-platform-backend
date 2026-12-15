<!--
Purpose:      Appended to the description of every write tool the School MCP server lists, so MCP
              clients know the tool only proposes a change.
Used by:      app/mcp_server/server.py
Placeholders: none
-->
This tool does not change anything by itself: it returns a preview and an action_id. The change is made only when confirm_action is called after the user approves.
