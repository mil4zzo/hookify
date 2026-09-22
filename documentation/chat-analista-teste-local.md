# Chat Analista — testar na sua máquina

> **Atualizado em 21/09: as migrations 149 e 150 já estão em produção**, aplicadas e
> provadas com o papel `chat_readonly` de verdade (ver
> `documentation/pendencias-imagem-e-chat.md`). O roteiro abaixo (ligar contra o
> laboratório) foi escrito ANTES disso e continua valendo como smoke test **grátis**
> (não gasta consulta no `chat_readonly` de produção) — mas ele testa dublês do
> `SupabaseChatStore` e da RLS, não o caminho real.
>
> **Para testar o caminho real** (PostgREST + RLS de produção, o que falta validar
> antes do deploy): pule os passos A/B/C abaixo e rode o backend normal
> (`python app/main.py` ou o `uvicorn` de sempre) com `CHAT_ENABLED=true` e
> `CHAT_DATABASE_URL` apontando para o pooler de produção — as duas linhas já estão
> prontas em `backend/.env`, só falta a senha do `chat_readonly`. O resto deste
> documento (seção "O que este arranjo NÃO cobre") explica a diferença.

As migrations **149** e **150** estavam pendentes quando este roteiro foi escrito, então
as tabelas e as funções do chat só existiam no laboratório (`hookify_lab`). Este roteiro
liga o chat contra o laboratório: os números são reais (o lab é um restore de
produção), e o banco de produção não é tocado em momento algum — é a opção para testar
de graça, sem gastar consulta real.

O que fala com o quê enquanto você testa:

| Parte | Vai para |
|---|---|
| Login, packs do topbar, Manager, tudo o mais | Supabase de **produção** (leitura normal) |
| Conversas, mensagens, escopo e consultas do chat | **laboratório local** |
| O modelo | API da Anthropic (só no modo real) |

---

**O teste é no app, no navegador** — é o passo C. O terminal serve só para subir o
backend e o frontend, como em qualquer dia de desenvolvimento. Os passos A e B são
atalhos opcionais para conferir o motor sem abrir a tela (e o A não gasta nada).

## Antes de começar: duas coisas que só você pode fazer

1. **Chave do modelo.** Crie em <https://console.anthropic.com> → API Keys e ponha um
   limite de gasto mensal (Settings → Limits). Cole na linha `ANTHROPIC_API_KEY=` que já
   está esperando no fim de `backend/.env` — o backend lê esse arquivo no boot, então não
   é preciso exportar nada. O arquivo é ignorado pelo git.

   Se a Anthropic responder **"Identity verification is required to continue"**, a
   organização precisa ser verificada no console e nenhum modelo responde até lá. Dá para
   seguir com a OpenAI enquanto isso, sem mudar nada além de duas linhas do `.env`:

   ```
   CHAT_PROVIDER=openai
   CHAT_OPENAI_MODEL=gpt-5.6-terra
   CHAT_OPENAI_REASONING_EFFORT=medium
   OPENAI_API_KEY=sk-...
   CHAT_PRICE_INPUT_USD_PER_MTOK=2
   CHAT_PRICE_OUTPUT_USD_PER_MTOK=12
   ```

   **Raciocínio ligado:** com `CHAT_PROVIDER=openai` o chat usa o Responses API, a porta
   da OpenAI que aceita ferramentas junto com raciocínio (o Chat Completions recusa as
   duas coisas juntas na família `gpt-5.6`). `medium` é o padrão do terra; `low` responde
   mais rápido e mais barato. Para um modelo sem raciocínio, há
   `CHAT_PROVIDER=openai-chat`.

   Medido no laboratório com `gpt-5.6-terra` e raciocínio `medium`: "qual anúncio teve o
   melhor hook rate" respondeu em 10 s por **US$ 0,014**, com o número idêntico ao da
   consulta de conferência.

   Para saber o que suas chaves alcançam antes de tentar na tela:
   `python scripts/chat_models_probe.py` (lista os modelos e faz um ping de 1 token).
   O custo estimado que aparece em `usage` usa os preços em `CHAT_PRICE_*`, que vêm
   configurados para a Anthropic; ajuste se for medir gasto com a OpenAI.
2. **Feche o backend que roda na porta 8000.** Ele é do worktree principal, num branch
   sem as rotas do chat; se ficar de pé, a tela recebe 404. O `run_local_chat.py` avisa
   antes de subir se a porta estiver ocupada.

Não ponha `CHAT_ENABLED=true` no `.env`: o `python app/main.py` normal ligaria o chat
contra o Supabase de produção, que ainda não tem as migrations. Quem liga é o script.

O laboratório já está pronto: 149 e 150 aplicadas, senha do `chat_readonly` definida,
dados até 2026-09-08.

---

## Passo A — a prova de graça (2 minutos, custo zero)

Roda uma pergunta inteira pelo caminho real (rota → freios → escopo → consultas → tela
de progresso → resposta gravada), com um modelo **roteirizado** no lugar do Opus. As
consultas SQL são de verdade; só o texto final é falso.

```bash
cd C:/projetos/Hookify-chat/backend
../../Hookify/backend/venv/Scripts/python.exe scripts/chat_smoke.py --list   # o que dá para analisar
../../Hookify/backend/venv/Scripts/python.exe scripts/chat_smoke.py          # a pergunta completa
```

Esperado ao final: `status: complete`, três passos de progresso, `lease SOLTO`,
`escopos abertos: 0` e `OK`.

Para escolher o recorte:

```bash
python scripts/chat_smoke.py --pack <pack_id> --user <user_id> \
  --from 2026-07-07 --to 2026-08-17 --event add_payment_info \
  --ask "Qual anúncio tem o pior CPR?"
```

## Passo B — a mesma prova com o Opus de verdade (custa ~US$ 0,10 a 1,00)

Com a chave já no `backend/.env`:

```bash
python scripts/chat_smoke.py --real --ask "Quais 3 anúncios devo pausar e por quê?"
```

É aqui que se vê a qualidade da resposta: se ele usa a fórmula certa, se respeita o
período, se diz "sem dado" em vez de zero. O rodapé mostra o custo real da pergunta.

## Passo C — a tela

Dois terminais.

```bash
# 1) backend (feche antes o que estiver na porta 8000)
cd C:/projetos/Hookify-chat/backend
../../Hookify/backend/venv/Scripts/python.exe scripts/run_local_chat.py

# 2) frontend — DESTE worktree (os outros não têm o chat) e em HTTPS, como você usa
cd C:/projetos/Hookify-chat/frontend
npx next dev --experimental-https -p 3000
```

Abrir <https://localhost:3000> a partir de outro worktree (`Hookify`, `Hookify-ds`) mostra
o app sem o ícone do Analista: o código do chat só existe no branch `feat/chat-analista`.

Abra <https://localhost:3000>, faça login normalmente e:

1. No topbar, selecione **um pack que apareça no `--list`** (packs criados depois do
   restore do laboratório não existem lá e o chat responde "pack não acessível").
2. Ligue **"datas do pack"** — o padrão de 30 dias pode cair fora do período do pack.
3. Clique no ícone de balão (**Analista**), à direita do topbar.

O que vale olhar: o cabeçalho com o setup, o progresso crescendo com o contador, a
resposta em markdown, o "N consultas · T" que abre, o botão Parar, fechar e reabrir o
drawer (a resposta continua), mudar o período no topo (aviso + "Nova conversa") e mudar
o evento (linha de sistema na conversa).

---

## Se a tela disser "Servidor offline"

`OPTIONS ... 400 Bad Request` em toda rota, no terminal do backend, é CORS. Duas causas
já encontradas e corrigidas, ambas exigindo apenas **reiniciar o backend**:

- **Origem.** O frontend em dev serve **HTTPS**, então a origem é `https://localhost:3000`.
  O `run_local_chat.py` chegou a sobrescrever a lista de origens do `.env` (que já tinha a
  variante https) por uma só com `http` — hoje ele **estende** a lista e imprime as origens
  aceitas no cabeçalho, para conferência.
- **Cabeçalhos.** O Sentry do navegador propaga `sentry-trace` e `baggage` para qualquer
  alvo `localhost`; os dois entraram no `allow_headers` de `app/main.py`. Em produção não
  aparecia porque a API fica noutro domínio, fora do alvo padrão do Sentry.

## O que este arranjo NÃO cobre

- **PostgREST e RLS.** Contra o laboratório, o backend fala SQL direto; a classe que
  conversa com o Supabase (`SupabaseChatStore`) e a RLS só são exercitadas depois da
  149/150 em produção. A RLS em si está provada em `supabase/tests/150_rls.test.sql`.
- **Vários workers.** Local roda um processo só; em produção são 4, e o lease é o que
  garante uma resposta por usuário.
- **Dados novos.** O laboratório é um retrato; packs e anúncios criados depois não estão lá.

## Voltar ao normal

Nada a desfazer: os scripts não escrevem em produção. As conversas de teste ficam no
laboratório (`public.chat_conversations`); para limpar:

```sql
truncate public.chat_messages, public.chat_conversations, public.chat_user_leases;
```

Se preferir não fechar o backend da porta 8000, suba o do chat em outra e aponte o
frontend para ela:

```bash
BACKEND_PORT=8010 python scripts/run_local_chat.py
# frontend/.env.local → NEXT_PUBLIC_API_BASE_URL=http://localhost:8010
```
