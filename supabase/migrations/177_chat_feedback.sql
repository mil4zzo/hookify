-- ===========================================================================
-- 177. Feedback nas respostas do chat (👍/👎 + comentario).
--
-- Fase de teste interno: quem usa julga a resposta NA HORA, vendo o que esperava, em
-- vez de juntar impressoes e recontar depois. O comentario e o que mais vale — diz o
-- que faltou, e vira ajuste de prompt, dicionario ou ferramenta nova.
--
-- Uma nota por resposta (a mensagem do assistente ja e de um usuario so): mudar
-- sobrescreve. NULL = sem feedback. Escrita so pelo backend (service_role), como o
-- resto de chat_messages; a RLS de leitura existente ja cobre as colunas novas, e o
-- chat_readonly continua sem enxergar a tabela.
--
-- Rollback: 177_rollback.sql.
-- ===========================================================================
BEGIN;

ALTER TABLE public.chat_messages
  ADD COLUMN feedback_rating smallint CHECK (feedback_rating IN (-1, 1)),
  ADD COLUMN feedback_text   text     CHECK (char_length(feedback_text) <= 2000),
  ADD COLUMN feedback_at     timestamptz;

-- Leitura do relatorio: so as mensagens COM feedback (poucas), sem varrer o historico.
CREATE INDEX chat_messages_feedback_idx ON public.chat_messages (feedback_at DESC)
  WHERE feedback_at IS NOT NULL;

DO $$
BEGIN
  IF has_table_privilege('chat_readonly', 'public.chat_messages', 'SELECT') THEN
    RAISE EXCEPTION '177 abortada: chat_readonly le chat_messages';
  END IF;
END $$;

COMMIT;
