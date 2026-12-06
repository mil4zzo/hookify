-- Volta atrás da 203. Só depois de voltar o backend: o `_write_local_statuses` novo chama
-- esta função e, sem ela, o sync e o toggle deixam de gravar status.
DROP FUNCTION IF EXISTS public.write_ad_statuses(uuid, text[], text[]);
