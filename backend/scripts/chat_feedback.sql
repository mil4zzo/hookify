-- Relatorio de feedback do Chat Analista (migration 177): cada resposta avaliada, com a
-- pergunta que a gerou, o que o modelo fez e o que custou. E o insumo para ajustar
-- prompt, dicionario e ferramentas depois da fase de teste.
--
--   psql "$DB_URL" -f backend/scripts/chat_feedback.sql            # ultimos 30 dias
--   psql "$DB_URL" -v dias=7 -f backend/scripts/chat_feedback.sql
--
-- Le com o papel de manutencao (le auth.users para mostrar quem avaliou). Nada aqui
-- escreve.
\if :{?dias}
\else
  \set dias 30
\endif
\pset pager off
\x on

select
  m.feedback_at::timestamp(0)                                     as quando,
  case m.feedback_rating when 1 then '👍' when -1 then '👎' else '—' end as nota,
  m.feedback_text                                                 as comentario,
  u.email                                                         as quem,
  c.title                                                         as conversa,
  q.content                                                       as pergunta,
  left(m.content, 600)                                            as resposta_inicio,
  m.status,
  m.failure_reason,
  m.usage ->> 'model'                                             as modelo,
  round((m.usage ->> 'cost_usd')::numeric, 4)                     as custo_usd,
  (m.usage ->> 'duration_ms')::int / 1000                         as segundos,
  jsonb_array_length(m.tool_calls)                                as consultas,
  (select string_agg(t ->> 'error', ' | ') from jsonb_array_elements(m.tool_calls) t
    where t ? 'error')                                            as erros_de_consulta,
  c.id                                                            as conversation_id,
  m.id                                                            as message_id
from public.chat_messages m
join public.chat_conversations c on c.id = m.conversation_id
left join auth.users u on u.id = m.user_id
-- a pergunta: a ultima mensagem do usuario ANTES desta resposta, na mesma conversa
left join lateral (
  select p.content from public.chat_messages p
  where p.conversation_id = m.conversation_id and p.role = 'user' and p.created_at <= m.created_at
  order by p.created_at desc limit 1
) q on true
where m.feedback_at is not null
  and m.feedback_at >= now() - make_interval(days => :dias)
order by m.feedback_at desc;

\x off
-- Resumo do periodo: quantas avaliacoes, quantas negativas, e quantas trazem comentario.
select count(*) as avaliacoes,
       count(*) filter (where feedback_rating = -1) as negativas,
       count(*) filter (where feedback_text is not null) as com_comentario
from public.chat_messages
where feedback_at >= now() - make_interval(days => :dias);
