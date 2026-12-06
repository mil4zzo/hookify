"""
`_fetch_parents_in_scope` responde escopo E linha atual dos pais numa ida (migration 209).

O QUE ISTO TRAVA
----------------
Até a 209 eram duas leituras por sync de conta: `present_parent_ids` (151) trazia os pares
campanha/conjunto do silo INTEIRO (102 mil anúncios de 12 contas no maior, para gravar os
pais de uma) e depois as linhas atuais de `parent_entities` iam em lotes de 200 pela URL
(43 idas na maior conta). Agora a RPC `parent_entities_in_scope` recebe os candidatos e
devolve UM valor jsonb {entity_id: linha atual | null}.

A equivalência do RESULTADO contra o caminho antigo está provada no lado SQL, em toda conta
do laboratório, em `supabase/tests/209_escopo_de_pais_pelos_candidatos.test.sql`. Aqui se
trava o lado Python: a forma da chamada, os lotes e a tradução da resposta.
"""
import unittest
from unittest import mock

from app.services import supabase_repo


class _FakeSB:
    def __init__(self, resposta=None, presentes=None):
        self._resposta = resposta
        self._presentes = presentes  # se dado, a RPC responde por ele (null para cada presente)
        self.chamadas = []

    def rpc(self, nome, params):
        self.chamadas.append((nome, dict(params)))
        if self._presentes is not None:
            data = {e: None for e in params["p_campaign_ids"] + params["p_adset_ids"] if e in self._presentes}
        else:
            data = self._resposta
        return type("_Rpc", (), {"execute": staticmethod(lambda: type("Res", (), {"data": data})())})()

    def table(self, nome):
        raise AssertionError(f"tabela `{nome}` tocada — escopo e linha atual vêm da RPC (209)")


def _run(sb, campanhas=(), conjuntos=(), user_id="u1"):
    with mock.patch.object(supabase_repo, "with_postgrest_retry", side_effect=lambda _l, fn: fn()):
        return supabase_repo._fetch_parents_in_scope(sb, user_id, list(campanhas), list(conjuntos))


class TestFetchParentsInScope(unittest.TestCase):
    def test_uma_chamada_com_silo_e_candidatos(self):
        sb = _FakeSB({})
        _run(sb, ["c1", "c2"], ["s1"], user_id="silo-x")
        self.assertEqual(sb.chamadas, [("parent_entities_in_scope", {
            "p_user_id": "silo-x", "p_campaign_ids": ["c1", "c2"], "p_adset_ids": ["s1"]})])

    def test_resposta_vira_mapa_e_pai_novo_fica_com_none(self):
        # null = pai com anúncio mas sem linha ainda: tem de continuar no escopo (é inserido).
        linha = {"level": "campaign", "daily_budget": 1000}
        sb = _FakeSB({"c1": linha, "s1": None})
        self.assertEqual(_run(sb, ["c1", "c9"], ["s1"]), {"c1": linha, "s1": None})

    def test_resposta_em_lista_de_um_objeto(self):
        sb = _FakeSB([{"c1": None}])
        self.assertEqual(_run(sb, ["c1"]), {"c1": None})

    def test_resposta_vazia_ou_estranha_nao_explode(self):
        for resposta in (None, [], {}, "lixo", [{"a": None}, {"b": None}]):
            self.assertEqual(_run(_FakeSB(resposta), ["c1"]), {}, resposta)

    def test_lotes_de_cinco_mil_somam_tudo(self):
        # 6.000 campanhas + 3.000 conjuntos = 2 idas; nada some na emenda dos lotes.
        campanhas = [f"c{i}" for i in range(6000)]
        conjuntos = [f"s{i}" for i in range(3000)]
        sb = _FakeSB(presentes=set(campanhas[::7] + conjuntos[::5]))
        out = _run(sb, campanhas, conjuntos)
        self.assertEqual(len(sb.chamadas), 2)
        self.assertEqual([len(p["p_campaign_ids"]) + len(p["p_adset_ids"]) for _, p in sb.chamadas], [5000, 4000])
        self.assertEqual(set(out), set(campanhas[::7] + conjuntos[::5]))

    def test_sem_candidatos_nao_chama(self):
        sb = _FakeSB({})
        self.assertEqual(_run(sb), {})
        self.assertEqual(sb.chamadas, [])

    def test_passa_pelo_retry_do_postgrest(self):
        # Queda transitória de HTTP/2 contra o Supabase é rotina: a ida fica no helper de retry.
        sb = _FakeSB({})
        with mock.patch.object(supabase_repo, "with_postgrest_retry", side_effect=lambda _l, fn: fn()) as retry:
            supabase_repo._fetch_parents_in_scope(sb, "u1", ["c1"], [])
        retry.assert_called_once()
        self.assertTrue(retry.call_args[0][0].startswith("parent_entities_in_scope"))


if __name__ == "__main__":
    unittest.main()
