-- Rollback da 176: some a view de tags do chat. O criterio de validacao com tag volta
-- a falhar na consulta (o backend precisa voltar junto: criteria.py anterior a 176).
BEGIN;
DROP VIEW IF EXISTS chat.tags;
COMMIT;
