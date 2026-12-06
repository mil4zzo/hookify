-- 207: mcp_calls guarda quantos packs a chamada usou e o erro (se houve).
-- Motivo: o teto de packs saiu em 05/12; um estouro de tempo (57014) com muitos packs
-- precisa ser contável no banco (o log do servidor some a cada deploy). O chat já grava
-- isso em tool_calls da mensagem + pack_ids da conversa.
-- Consulta: select packs, count(*) from mcp_calls where error like '%57014%' group by 1;
ALTER TABLE public.mcp_calls
  ADD COLUMN IF NOT EXISTS packs smallint,
  ADD COLUMN IF NOT EXISTS error text CHECK (char_length(error) <= 300);
