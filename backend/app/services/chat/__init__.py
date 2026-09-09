"""Chat Analista — o agente que conversa com os dados dos packs.

Spec: documentation/chat-analista-design.md. Plano: chat-analista-implementacao.md.

Modulos:
  sandbox.py   conexao direta como chat_readonly + run_query (a unica porta ao banco)
  scope.py     resolve o escopo de uma mensagem (packs, dono, evento, corte de MQL, cerca)
               e abre/fecha o token em chat.query_scopes
  prompt.py    system prompt: regras + dicionario de metricas + setup da conversa
"""
