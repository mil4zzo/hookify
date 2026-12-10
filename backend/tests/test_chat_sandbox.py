# -*- coding: utf-8 -*-
"""Sandbox do chat: o wrapper e os tetos (unitario), e o caminho real contra o
laboratorio quando CHAT_DATABASE_URL aponta para ele.

Os testes de laboratorio exigem a migration 150 aplicada e a senha do papel:
    CHAT_DATABASE_URL=postgresql://chat_readonly:lab_chat@127.0.0.1:5432/hookify_lab
Sem a variavel, sao pulados (a suite normal nao toca em banco).
"""
import asyncio
import os
import time
import unittest

from app.services.chat import sandbox
from app.services.chat.sandbox import build_wrapper, cap_rows


class TestWrapper(unittest.TestCase):
    def test_strips_one_trailing_semicolon_only(self) -> None:
        w = build_wrapper("select 1;")
        self.assertIn("\nselect 1\n) q limit 501) t", w)
        self.assertNotIn(";", w)

    def test_inner_semicolon_stays_and_will_be_a_syntax_error(self) -> None:
        w = build_wrapper("select 1; drop table x")
        self.assertIn("select 1; drop table x", w)

    def test_trailing_line_comment_is_stripped(self) -> None:
        # comentario no FIM do texto sai (o modelo faz isso); a quebra de linha antes
        # do fechamento continua la para qualquer '--' que sobreviva
        w = build_wrapper("select 1 -- comentario")
        self.assertTrue(w.endswith("\nselect 1\n) q limit 501) t"), w)

    def test_trailing_comment_after_semicolon(self) -> None:
        # a forma mais comum do modelo: `select ...; -- top gastos`
        w = build_wrapper("select 1; -- top gastos")
        self.assertIn("\nselect 1\n) q limit 501) t", w)
        self.assertNotIn(";", w)
        self.assertNotIn("top gastos", w)

    def test_comment_then_semicolon_then_comment(self) -> None:
        w = build_wrapper("select 1 -- a\n; -- b")
        self.assertTrue(w.endswith("\nselect 1\n) q limit 501) t"), w)

    def test_inner_line_comment_kept(self) -> None:
        w = build_wrapper("select 1 -- a\nfrom ad_daily")
        self.assertIn("select 1 -- a\nfrom ad_daily", w)

    def test_empty_sql_rejected(self) -> None:
        with self.assertRaises(ValueError):
            build_wrapper("  ;; ")

    def test_limit_is_max_rows_plus_one(self) -> None:
        self.assertIn("limit 11)", build_wrapper("select 1", max_rows=10))


class TestCaps(unittest.TestCase):
    def test_row_cap(self) -> None:
        rows = [{"i": i} for i in range(501)]
        kept, reason = cap_rows(rows, 500, 10 ** 9)
        self.assertEqual(len(kept), 500)
        self.assertEqual(reason, "rows")

    def test_byte_cap_keeps_prefix(self) -> None:
        rows = [{"t": "x" * 1000} for _ in range(100)]
        kept, reason = cap_rows(rows, 500, 5000)
        self.assertEqual(reason, "bytes")
        self.assertTrue(0 < len(kept) < 100)
        self.assertEqual(kept, rows[: len(kept)])

    def test_no_cap(self) -> None:
        rows = [{"i": 1}, {"i": 2}]
        self.assertEqual(cap_rows(rows, 500, 40_000), (rows, None))

    def test_byte_cap_never_returns_empty_when_there_is_a_row(self) -> None:
        rows = [{"t": "x" * 100_000}]
        kept, reason = cap_rows(rows, 500, 100)
        self.assertEqual(len(kept), 1)  # uma linha gigante passa inteira; o modelo ve o aviso


class TestRunQueryWithoutDatabase(unittest.TestCase):
    def test_unavailable_is_an_error_result_not_an_exception(self) -> None:
        from app.core import config

        old = config.CHAT_DATABASE_URL
        config.CHAT_DATABASE_URL = None
        try:
            res = asyncio.run(sandbox.run_query("select 1", "00000000-0000-4000-8000-000000000000"))
        finally:
            config.CHAT_DATABASE_URL = old
        self.assertFalse(res.ok)
        self.assertEqual(res.sqlstate, "UNAVAILABLE")
        self.assertIn("error", res.as_tool_payload())

    def test_empty_sql_is_an_error_result(self) -> None:
        res = asyncio.run(sandbox.run_query("", "t"))
        self.assertEqual(res.sqlstate, "EMPTY")

    def test_pool_creation_failure_is_unavailable_not_exception(self) -> None:
        """asyncpg ausente na imagem, pooler recusando: tool_result, nao traceback."""
        from unittest import mock

        async def _boom():
            raise ImportError("No module named asyncpg")

        with mock.patch.object(sandbox, "get_pool", _boom):
            res = asyncio.run(sandbox.run_query("select 1", "t"))
        self.assertFalse(res.ok)
        self.assertEqual(res.sqlstate, "UNAVAILABLE")

    def test_pool_busy_is_reported_as_busy_not_timeout(self) -> None:
        """Esperar pela unica conexao e capacidade: o modelo nao pode reescrever a
        consulta (ela nao rodou) nem ler 'passou do limite de 12 s'."""
        from unittest import mock

        class _Acquire:
            async def __aenter__(self):
                raise asyncio.TimeoutError()

            async def __aexit__(self, *a):
                return False

        class _Pool:
            def acquire(self, timeout=None):
                return _Acquire()

        async def _pool():
            return _Pool()

        with mock.patch.object(sandbox, "get_pool", _pool):
            res = asyncio.run(sandbox.run_query("select 1", "t"))
        self.assertEqual(res.sqlstate, "BUSY")
        self.assertIn("NAO rodou", res.error)
        self.assertNotIn("limite", res.error)

    def test_cancel_sem_confirmacao_nao_prende_a_conexao(self) -> None:
        """10/12: timeout do cliente; o ROLLBACK espera para sempre o pooler confirmar o
        cancelamento. A consulta tem de voltar e a conexao tem de sair do pool derrubada,
        senao toda consulta seguinte do processo e BUSY."""
        from unittest import mock

        from app.core import config

        log: list[str] = []

        class _Tx:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                await asyncio.Event().wait()  # o ROLLBACK que nunca volta

        class _Conn:
            def transaction(self, readonly=False):
                return _Tx()

            async def execute(self, *a, **k):
                return None

            async def fetchval(self, sql, *a, timeout=None):
                if timeout is not None:
                    raise asyncio.TimeoutError()

            def terminate(self):
                log.append("terminate")

        class _Acquire:
            async def __aenter__(self):
                return _Conn()

            async def __aexit__(self, *a):
                log.append("release")

        class _Pool:
            def acquire(self, timeout=None):
                return _Acquire()

        async def _pool():
            return _Pool()

        async def _go():
            return await asyncio.wait_for(sandbox.run_query("select 1", "t"), 5)

        with mock.patch.object(sandbox, "get_pool", _pool), mock.patch.object(
            sandbox, "_ROLLBACK_GRACE_S", 0.05
        ), mock.patch.object(config, "CHAT_SANDBOX_CLIENT_TIMEOUT_S", 0):
            res = asyncio.run(_go())
        self.assertEqual(res.sqlstate, "57014")
        self.assertEqual(log, ["terminate", "release"])


LAB = os.environ.get("CHAT_DATABASE_URL", "")


@unittest.skipUnless(LAB and "supabase.co" not in LAB, "sem CHAT_DATABASE_URL de laboratorio")
class TestRunQueryAgainstLab(unittest.TestCase):
    """Roda COMO chat_readonly, pelo mesmo caminho do agente. Nao precisa de escopo:
    as checagens de sabotagem com escopo vivem em supabase/tests/150_sandbox.test.sql."""

    TOKEN = "00000000-0000-4000-8000-000000000000"

    def setUp(self) -> None:
        from app.core import config

        config.CHAT_DATABASE_URL = LAB

    @staticmethod
    def _q(sql: str, token: str = TOKEN, params=None):
        """Consulta + fechamento do pool no MESMO event loop: o pool do asyncpg
        pertence ao loop em que nasceu (em producao ha um loop por worker; aqui
        cada asyncio.run cria e destroi o seu)."""

        async def _go():
            try:
                return await sandbox.run_query(sql, token, params)
            finally:
                await sandbox.close_pool()

        return asyncio.run(_go())

    def test_select_one(self) -> None:
        res = self._q("select 1 as um, 'a' as texto")
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.rows, [{"um": 1, "texto": "a"}])

    def test_501_rows_truncated(self) -> None:
        res = self._q("select g from generate_series(1, 1000) g")
        self.assertTrue(res.ok, res.error)
        self.assertEqual(len(res.rows), 500)
        self.assertTrue(res.truncated)
        self.assertEqual(res.truncated_reason, "rows")
        self.assertIn("hint", res.as_tool_payload())

    def test_syntax_error_comes_back_readable(self) -> None:
        res = self._q("selec 1")
        self.assertFalse(res.ok)
        self.assertEqual(res.sqlstate, "42601")

    def test_unknown_column_is_the_postgres_message(self) -> None:
        res = self._q("select nao_existe from ad_daily")
        self.assertFalse(res.ok)
        self.assertEqual(res.sqlstate, "42703")
        self.assertIn("nao_existe", res.error)

    def test_public_table_denied(self) -> None:
        res = self._q("select count(*) from public.ad_metrics")
        self.assertEqual(res.sqlstate, "42501")

    def test_timeout_cancels_at_10s(self) -> None:
        t0 = time.perf_counter()
        res = self._q("select pg_sleep(20)")
        dt = time.perf_counter() - t0
        self.assertEqual(res.sqlstate, "57014", res.error)
        self.assertLess(dt, 13)

    def test_set_local_timeout_is_what_cancels(self) -> None:
        """Prova que o SET LOCAL do wrapper vale — nao so o ALTER ROLE de 10 s.
        Com o teto do config em 3 s, pg_sleep(20) cai em ~3 s."""
        from app.core import config

        old = config.CHAT_SANDBOX_STATEMENT_TIMEOUT_S
        config.CHAT_SANDBOX_STATEMENT_TIMEOUT_S = 3
        try:
            t0 = time.perf_counter()
            res = self._q("select pg_sleep(20)")
            dt = time.perf_counter() - t0
        finally:
            config.CHAT_SANDBOX_STATEMENT_TIMEOUT_S = old
        self.assertEqual(res.sqlstate, "57014", res.error)
        self.assertLess(dt, 5)

    def test_bind_params_carry_quotes_safely(self) -> None:
        """Nome de anuncio e texto de terceiros: entra por parametro e volta intacto."""
        res = self._q("select $1::text as x, cardinality($2::text[]) as n", params=["a'b; drop table x", ["p", "q"]])
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.rows, [{"x": "a'b; drop table x", "n": 2}])

    def test_token_unknown_gives_zero_rows_not_error(self) -> None:
        res = self._q("select count(*) as n from ad_daily")
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.rows, [{"n": 0}])


if __name__ == "__main__":
    unittest.main()
