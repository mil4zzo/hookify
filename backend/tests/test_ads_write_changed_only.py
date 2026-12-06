# -*- coding: utf-8 -*-
"""F7 (2026-09-13): o refresh grava em `ads` só o que mudou.

O QUE ISTO TRAVA
----------------
Antes, todo refresh regravava TODOS os anúncios do pack idênticos (8,7 GB de WAL em 18
dias numa tabela de 276 MB), regravava a vinculação ao pack de quem já estava nele, fazia
uma consulta de transcrição POR NOME e regravava os campos de miniatura de todos os
anúncios cujo nome já estava em cache (mais 3,1 GB). Cada regravação também desfaz o
index-only scan da migration 152.

Invariante: o conteúdo de `ads` depois do F7 é o mesmo que o código antigo produziria —
só deixa de gravar o que já está igual. Por isso:
- a comparação é GENÉRICA (todo campo gravado), e um teste de guarda falha se alguém
  gravar um campo que a leitura prévia não traz;
- data de criação compara instante (a Meta manda -0300, o banco devolve +00:00), e NULL
  na linha nova não é mudança (o trigger da 115 preserva o valor gravado);
- sem leitura prévia (criação de pack) tudo é gravado e vinculado, como antes.
"""
import copy
import unittest
from unittest import mock

from app.services import supabase_repo
from app.services.thumbnail_cache import CachedThumb

PACK = "11111111-1111-4111-8111-000000000007"
OUTRO_PACK = "22222222-2222-4222-8222-000000000007"


# ------------------------------------------------------------------ dublê do Supabase

class _Res:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, sb, table):
        self.sb, self.table = sb, table
        self.op, self.payload, self.filters = None, None, {}

    def select(self, fields):
        self.op, self.payload = "select", fields
        return self

    def upsert(self, rows, on_conflict=None):
        self.op, self.payload = "upsert", rows
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    def eq(self, col, val):
        self.filters[col] = val
        return self

    def in_(self, col, vals):
        self.filters[col] = list(vals)
        return self

    def or_(self, expr):
        self.filters["or"] = expr
        return self

    def filter(self, col, op, criteria):
        self.filters[f"{col}.{op}"] = criteria
        return self

    def limit(self, n):
        self.filters["limit"] = n
        return self

    def range(self, a, b):
        self.filters["range"] = (a, b)
        return self

    @property
    def not_(self):
        self._negate = True
        return self

    def is_(self, col, val):
        prefix = "not." if getattr(self, "_negate", False) else ""
        self.filters[f"{prefix}{col}.is"] = val
        self._negate = False
        return self

    def order(self, col, desc=False):
        self.filters["order"] = col
        return self

    def gt(self, col, val):
        self.filters[f"{col}.gt"] = val
        return self

    def execute(self):
        self.sb.calls.append((self.table, self.op, self.payload, dict(self.filters)))
        if self.op == "select" and self.table == "ad_transcriptions":
            if "ad_name.in" in self.filters:
                if self.sb.fail_transcription_batch:
                    raise RuntimeError("HTTP 400: lista mal formada")
                raw = self.filters["ad_name.in"]
                return _Res([t for t in self.sb.transcriptions
                             if supabase_repo._postgrest_in_list([t["ad_name"]])[1:-1] in raw])
            name = self.filters.get("ad_name")
            return _Res([t for t in self.sb.transcriptions if t["ad_name"] == name][:1])
        if self.op == "select" and self.table == "ads":
            if self.sb.fail_thumb_read:
                raise RuntimeError("queda de rede")
            ids = set(self.filters.get("ad_id", []))
            return _Res([dict(r, ad_id=aid) for aid, r in self.sb.thumbs.items() if aid in ids])
        return _Res([])


class _Rpc:
    def __init__(self, sb, name, params):
        self.sb, self.name, self.params = sb, name, params

    def execute(self):
        self.sb.rpcs.append((self.name, dict(self.params)))
        if self.name == "cached_thumbs_by_ad_names":
            return _Res(self._cached_thumbs_by_ad_names())
        return _Res({"rows_updated": 0, "status": "success"})

    def _cached_thumbs_by_ad_names(self):
        """O que a RPC da 210 devolve: por chave lower(strip) do pedido, o menor ad_id com miniatura."""
        self.sb.name_queries += 1
        if self.sb.db_timeout_on_name_query == self.sb.name_queries:
            raise supabase_repo.DBConcurrencyTimeout("fila cheia")
        if self.sb.name_queries in self.sb.fail_on_name_query:
            raise RuntimeError("queda no lote")
        chaves = {n.strip().lower() for n in self.params["p_ad_names"] if n.strip()}
        com_miniatura = sorted((r for r in self.sb.ads_by_name if (r.get("thumb_storage_path") or "").strip()),
                               key=lambda r: r["ad_id"])
        saida = {}
        for r in com_miniatura:
            saida.setdefault(r["ad_name"].strip().lower(), r)
        # A ordem do jsonb_agg não é garantida: devolver fora da ordem de ad_id.
        return [dict(r) for k, r in sorted(saida.items(), reverse=True) if k in chaves]


class _FakeSB:
    def __init__(self, transcriptions=None, thumbs=None, fail_thumb_read=False, fail_transcription_batch=False,
                 ads_by_name=None, fail_on_name_query=None, db_timeout_on_name_query=None):
        self.calls, self.rpcs = [], []
        self.ads_by_name = [dict(r, ad_id=r.get("ad_id") or f"{i:08d}") for i, r in enumerate(ads_by_name or [])]
        self.name_queries = 0
        self.fail_on_name_query = set(fail_on_name_query or ())  # números das chamadas que falham
        self.db_timeout_on_name_query = db_timeout_on_name_query
        self.transcriptions = transcriptions or []
        self.thumbs = thumbs or {}
        self.fail_thumb_read = fail_thumb_read
        self.fail_transcription_batch = fail_transcription_batch

    def table(self, name):
        return _Query(self, name)

    def rpc(self, name, params):
        return _Rpc(self, name, params)

    def upserted_ad_ids(self):
        return [r["ad_id"] for (t, op, rows, _f) in self.calls if t == "ads" and op == "upsert" for r in rows]

    def attached_ad_ids(self):
        return [aid for (n, p) in self.rpcs if n == "batch_add_pack_id_to_arrays" for aid in p["p_ids_to_update"]]


def _ad(ad_id, **over):
    ad = {
        "ad_id": ad_id,
        "ad_name": f"AD {ad_id}",
        "account_id": "act_1",
        "campaign_id": "c1",
        "campaign_name": "Campanha",
        "adset_id": "s1",
        "adset_name": "Conjunto",
        "effective_status": "ACTIVE",
        "creative": {"video_id": f"v{ad_id}", "thumbnail_url": f"https://t/{ad_id}", "body": {"texto": "oi"}},
        "adcreatives_videos_ids": [],
        "adcreatives_videos_thumbs": [],
        "meta_created_time": "2026-09-05T23:52:32-0300",
    }
    ad.update(over)
    return ad


def _gravado(formatted, pack_ids=(PACK,)):
    """O que `get_existing_ads_map` devolveria depois de gravar `formatted`: a mesma linha,
    com a data no formato do banco e o pack vinculado."""
    snap = {}
    for row in supabase_repo._build_ads_rows(formatted, "u1"):
        stored = {k: v for k, v in row.items() if k not in ("user_id", "updated_at")}
        stored["meta_created_time"] = "2026-09-06T02:52:32+00:00"
        stored["pack_ids"] = list(pack_ids)
        snap[row["ad_id"]] = stored
    return snap


class _Base(unittest.TestCase):
    def setUp(self):
        patches = [
            mock.patch.object(supabase_repo, "with_postgrest_retry", side_effect=lambda _l, fn: fn()),
            mock.patch.object(supabase_repo.time, "sleep", lambda *_a: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _upsert(self, sb, formatted, existing, pack_id=PACK):
        supabase_repo.upsert_ads(None, formatted, "u1", pack_id, sb_client=sb, existing_ads_map=existing)


# ------------------------------------------------------------------ anúncios

class TestUpsertAdsGravaSoOQueMudou(_Base):
    def test_refresh_sem_mudanca_nao_grava_nem_vincula(self):
        formatted = [_ad("1"), _ad("2"), _ad("3")]
        sb = _FakeSB()
        self._upsert(sb, formatted, _gravado(formatted))
        self.assertEqual(sb.upserted_ad_ids(), [])
        self.assertEqual(sb.attached_ad_ids(), [])

    def test_status_mudou_grava_so_ele(self):
        formatted = [_ad("1"), _ad("2"), _ad("3")]
        existing = _gravado(formatted)
        formatted[1] = _ad("2", effective_status="PAUSED")
        sb = _FakeSB()
        self._upsert(sb, formatted, existing)
        self.assertEqual(sb.upserted_ad_ids(), ["2"])

    def test_anuncio_novo_grava_e_vincula(self):
        existing = _gravado([_ad("1")])
        sb = _FakeSB()
        self._upsert(sb, [_ad("1"), _ad("9")], existing)
        self.assertEqual(sb.upserted_ad_ids(), ["9"])
        self.assertEqual(sb.attached_ad_ids(), ["9"])

    def test_mesma_data_de_criacao_em_outro_fuso_nao_e_mudanca(self):
        # _gravado guarda +00:00; a linha nova vem da Meta em -0300. Mesmo instante.
        formatted = [_ad("1")]
        sb = _FakeSB()
        self._upsert(sb, formatted, _gravado(formatted))
        self.assertEqual(sb.upserted_ad_ids(), [])

    def test_data_de_criacao_diferente_e_mudanca(self):
        existing = _gravado([_ad("1")])
        sb = _FakeSB()
        self._upsert(sb, [_ad("1", meta_created_time="2026-09-07T10:00:00-0300")], existing)
        self.assertEqual(sb.upserted_ad_ids(), ["1"])

    def test_data_de_criacao_nula_na_linha_nova_nao_e_mudanca(self):
        # O trigger trg_ads_preserve_meta_created_time (115) manteria a data gravada.
        existing = _gravado([_ad("1")])
        sb = _FakeSB()
        self._upsert(sb, [_ad("1", meta_created_time=None)], existing)
        self.assertEqual(sb.upserted_ad_ids(), [])

    def test_criativo_mudou_por_dentro_grava(self):
        existing = _gravado([_ad("1")])
        novo = _ad("1")
        novo["creative"]["body"]["texto"] = "texto novo"
        sb = _FakeSB()
        self._upsert(sb, [novo], existing)
        self.assertEqual(sb.upserted_ad_ids(), ["1"])

    def test_null_gravado_e_texto_vazio_novo_conta_como_mudanca(self):
        # Igualdade estrita: o código antigo gravaria "" por cima de NULL.
        existing = _gravado([_ad("1")])
        existing["1"]["campaign_name"] = None
        sb = _FakeSB()
        self._upsert(sb, [_ad("1", campaign_name="")], existing)
        self.assertEqual(sb.upserted_ad_ids(), ["1"])

    def test_refresh_sem_mudanca_com_transcricao_vinculada_nao_envia_nada_a_ads(self):
        formatted = [_ad("1"), _ad("2")]
        existing = _gravado(formatted)
        for snap in existing.values():
            snap["transcription_id"] = "t1"
        sb = _FakeSB(transcriptions=[{"id": "t1", "ad_name": "AD 1", "ad_ids": ["1"]},
                                     {"id": "t1", "ad_name": "AD 2", "ad_ids": ["2"]}])
        self._upsert(sb, formatted, existing)
        self.assertEqual([c for c in sb.calls if c[0] == "ads" and c[1] in ("upsert", "update")], [])
        self.assertEqual(sb.attached_ad_ids(), [])

    def test_ja_vinculado_nao_chama_vinculo_mas_quem_nao_esta_sim(self):
        formatted = [_ad("1"), _ad("2")]
        existing = _gravado(formatted)
        existing["2"]["pack_ids"] = [OUTRO_PACK]
        sb = _FakeSB()
        self._upsert(sb, formatted, existing)
        self.assertEqual(sb.upserted_ad_ids(), [])
        self.assertEqual(sb.attached_ad_ids(), ["2"])

    def test_criacao_de_pack_sem_leitura_previa_grava_e_vincula_tudo(self):
        sb = _FakeSB()
        self._upsert(sb, [_ad("1"), _ad("2")], None)
        self.assertEqual(sb.upserted_ad_ids(), ["1", "2"])
        self.assertEqual(sb.attached_ad_ids(), ["1", "2"])

    def test_refresh_com_leitura_vazia_grava_e_vincula_tudo(self):
        sb = _FakeSB()
        self._upsert(sb, [_ad("1"), _ad("2")], {})
        self.assertEqual(sb.upserted_ad_ids(), ["1", "2"])
        self.assertEqual(sb.attached_ad_ids(), ["1", "2"])

    def test_comparacao_nao_altera_a_leitura_previa(self):
        formatted = [_ad("1")]
        existing = _gravado(formatted)
        antes = copy.deepcopy(existing)
        self._upsert(_FakeSB(), formatted, existing)
        self.assertEqual(existing, antes)

    def test_guarda_todo_campo_gravado_esta_na_leitura_previa(self):
        # Campo gravado que a leitura não traz faria a comparação achar "igual" e perder a
        # mudança para sempre. Se este teste falhar, inclua o campo em EXISTING_ADS_SELECT_FIELDS.
        lidos = set(supabase_repo.EXISTING_ADS_SELECT_FIELDS.split(","))
        gravados = set(supabase_repo._build_ads_rows([_ad("1")], "u1")[0])
        faltando = gravados - supabase_repo._ADS_ROW_UNCOMPARED_KEYS - lidos
        self.assertEqual(faltando, set())
        self.assertIn("pack_ids", lidos)
        self.assertIn("transcription_id", lidos)

    def test_sabotagem_sem_comparacao_grava_todos(self):
        formatted = [_ad("1"), _ad("2")]
        sb = _FakeSB()
        with mock.patch.object(supabase_repo, "_ads_row_changed", return_value=True):
            self._upsert(sb, formatted, _gravado(formatted))
        self.assertEqual(sb.upserted_ad_ids(), ["1", "2"])

    def test_data_de_criacao_nova_sobre_null_gravado_e_mudanca(self):
        existing = _gravado([_ad("1")])
        existing["1"]["meta_created_time"] = None
        sb = _FakeSB()
        self._upsert(sb, [_ad("1")], existing)
        self.assertEqual(sb.upserted_ad_ids(), ["1"])

    def test_varias_linhas_diarias_do_mesmo_anuncio_comparam_a_linha_final(self):
        # O dedupe mantém a classificação definitiva quando a última linha diária vem sem
        # evidência de mídia; é essa linha final que se compara com o gravado.
        video = _ad("1")
        sem_evidencia = _ad("1", creative={}, adcreatives_videos_ids=[], adcreatives_videos_thumbs=[])
        existing = _gravado([video, sem_evidencia])
        sb = _FakeSB()
        self._upsert(sb, [video, sem_evidencia], existing)
        self.assertEqual(sb.upserted_ad_ids(), [])


class TestParseInstant(unittest.TestCase):
    def test_formatos_equivalentes(self):
        p = supabase_repo._parse_instant
        self.assertEqual(p("2026-09-05T23:52:32-0300"), p("2026-09-06T02:52:32+00:00"))
        self.assertEqual(p("2026-09-06T02:52:32Z"), p("2026-09-06T02:52:32+00:00"))
        self.assertEqual(p("2026-09-06T02:52:32.000000+00:00"), p("2026-09-06T02:52:32+00:00"))
        self.assertIsNone(p(None))
        self.assertIsNone(p("não é data"))


# ------------------------------------------------------------------ transcrições

class TestTranscricaoSoOQueFalta(_Base):
    def _sync(self, sb, pairs, existing=None):
        supabase_repo._sync_ads_transcription_links(None, "u1", pairs, sb_client=sb, existing_ads_map=existing)

    def _ads_updates(self, sb):
        return [c for c in sb.calls if c[0] == "ads" and c[1] == "update"]

    def test_leitura_previa_com_todos_vinculados_nao_envia_update(self):
        sb = _FakeSB(transcriptions=[{"id": "t1", "ad_name": "AD X", "ad_ids": ["1", "2"]}])
        existing = {"1": {"transcription_id": "t1"}, "2": {"transcription_id": "t1"}}
        self._sync(sb, [("1", "AD X"), ("2", "AD X")], existing)
        self.assertEqual(self._ads_updates(sb), [])

    def test_so_o_pendente_recebe_update(self):
        sb = _FakeSB(transcriptions=[{"id": "t1", "ad_name": "AD X", "ad_ids": ["1", "2"]}])
        existing = {"1": {"transcription_id": "t1"}, "2": {"transcription_id": None}}
        self._sync(sb, [("1", "AD X"), ("2", "AD X")], existing)
        updates = self._ads_updates(sb)
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0][3]["ad_id"], ["2"])

    def test_vinculado_a_outra_transcricao_recebe_update(self):
        sb = _FakeSB(transcriptions=[{"id": "t1", "ad_name": "AD X", "ad_ids": ["1"]}])
        self._sync(sb, [("1", "AD X")], {"1": {"transcription_id": "t-recriada-antes"}})
        self.assertEqual(self._ads_updates(sb)[0][3]["ad_id"], ["1"])

    def test_anuncio_fora_da_leitura_previa_recebe_update(self):
        sb = _FakeSB(transcriptions=[{"id": "t1", "ad_name": "AD X", "ad_ids": []}])
        self._sync(sb, [("9", "AD X")], {"1": {"transcription_id": "t1"}})
        self.assertEqual(self._ads_updates(sb)[0][3]["ad_id"], ["9"])

    def test_sem_leitura_previa_envia_para_todos(self):
        sb = _FakeSB(transcriptions=[{"id": "t1", "ad_name": "AD X", "ad_ids": ["1", "2"]}])
        self._sync(sb, [("1", "AD X"), ("2", "AD X")], None)
        self.assertEqual(self._ads_updates(sb)[0][3]["ad_id"], ["1", "2"])

    def test_consulta_por_lote_de_nomes_e_nao_por_nome(self):
        pairs = [(str(i), f"AD [{i}] | teste") for i in range(120)]
        sb = _FakeSB()
        self._sync(sb, pairs)
        consultas = [c for c in sb.calls if c[0] == "ad_transcriptions" and c[1] == "select"]
        self.assertLessEqual(len(consultas), 3)

    def test_lotes_respeitam_o_tamanho_da_url(self):
        nomes = [f"ADNV{i:03d} - [ONGOING] [EUINVESTIDOR31] [CAPTACAO] | teste / variação {i}" for i in range(300)]
        lotes = list(supabase_repo._batches_by_url_length(nomes, max_chars=4000))
        self.assertEqual(sum(len(l) for l in lotes), 300)
        self.assertGreater(len(lotes), 1)
        for lote in lotes:
            # Parênteses codificados (%28 %29) somam 6; a última vírgula contada não vai.
            self.assertLessEqual(len(supabase_repo.quote(supabase_repo._postgrest_in_list(lote), safe="")), 4000 + 6)

    def test_lista_escapada_no_builder_real_do_postgrest(self):
        from postgrest import SyncPostgrestClient

        nomes = ['VIDEO "DEPOIMENTO" (v2), final', "barra" + chr(92) + "invertida", "normal"]
        q = SyncPostgrestClient("http://localhost").from_("ad_transcriptions").select("id").filter(
            "ad_name", "in", supabase_repo._postgrest_in_list(nomes)
        )
        enviado = dict(q.params)["ad_name"]
        bs = chr(92)
        esperado = ('in.("VIDEO ' + bs + '"DEPOIMENTO' + bs + '" (v2), final",'
                    '"barra' + bs + bs + 'invertida","normal")')
        self.assertEqual(enviado, esperado)

    def test_nome_com_aspas_encontra_a_transcricao(self):
        nome = 'VIDEO "DEPOIMENTO" (v2)'
        sb = _FakeSB(transcriptions=[{"id": "t1", "ad_name": nome, "ad_ids": []}])
        self._sync(sb, [("1", nome)])
        updates = [c for c in sb.calls if c[0] == "ad_transcriptions" and c[1] == "update"]
        self.assertEqual(len(updates), 1)

    def test_lote_que_falha_cai_para_consulta_por_nome_e_segue(self):
        sb = _FakeSB(
            transcriptions=[{"id": "t1", "ad_name": "AD X", "ad_ids": []}],
            fail_transcription_batch=True,
        )
        self._sync(sb, [("1", "AD X"), ("2", "AD Y")])
        por_nome = [c for c in sb.calls if c[0] == "ad_transcriptions" and c[1] == "select" and "ad_name" in c[3]]
        self.assertEqual(len(por_nome), 2)
        updates = [c for c in sb.calls if c[0] == "ad_transcriptions" and c[1] == "update"]
        self.assertEqual(len(updates), 1)

    def test_transcricao_com_ad_ids_nulo(self):
        sb = _FakeSB(transcriptions=[{"id": "t1", "ad_name": "AD X", "ad_ids": None}])
        self._sync(sb, [("1", "AD X")])
        updates = [c for c in sb.calls if c[0] == "ad_transcriptions" and c[1] == "update"]
        self.assertEqual(updates[0][2]["ad_ids"], ["1"])

    def test_vinculo_completo_nao_regrava_a_transcricao(self):
        sb = _FakeSB(transcriptions=[{"id": "t1", "ad_name": "AD X", "ad_ids": ["1", "2"]}])
        self._sync(sb, [("1", "AD X"), ("2", "AD X")])
        self.assertEqual([c for c in sb.calls if c[0] == "ad_transcriptions" and c[1] == "update"], [])
        updates_ads = [c for c in sb.calls if c[0] == "ads" and c[1] == "update"]
        self.assertEqual(len(updates_ads), 1)
        # Só as linhas sem o vínculo certo são tocadas no banco.
        self.assertEqual(updates_ads[0][3]["or"], "transcription_id.is.null,transcription_id.neq.t1")

    def test_anuncio_novo_no_nome_entra_em_ad_ids(self):
        sb = _FakeSB(transcriptions=[{"id": "t1", "ad_name": "AD X", "ad_ids": ["1"]}])
        self._sync(sb, [("1", "AD X"), ("7", "AD X")])
        updates = [c for c in sb.calls if c[0] == "ad_transcriptions" and c[1] == "update"]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0][2]["ad_ids"], ["1", "7"])

    def test_nome_sem_transcricao_nao_grava_nada(self):
        sb = _FakeSB()
        self._sync(sb, [("1", "AD SEM")])
        self.assertEqual([c for c in sb.calls if c[1] == "update"], [])


# ------------------------------------------------------------------ miniaturas

class TestMiniaturaSoOQueMudou(_Base):
    def _cached(self, path="thumbs/a.jpg", at="2026-09-10T12:00:00+00:00", src="https://src/a"):
        return CachedThumb(storage_path=path, public_url="", cached_at=at, source_url=src)

    def _run(self, sb, mapping):
        with mock.patch.object(supabase_repo, "get_supabase_service", return_value=sb):
            return supabase_repo.update_ads_thumbnail_cache("u1", mapping)

    def _upserted(self, sb):
        return [r["ad_id"] for (t, op, rows, _f) in sb.calls if t == "ads" and op == "upsert" for r in rows]

    def test_miniatura_igual_nao_regrava(self):
        sb = _FakeSB(thumbs={"1": {"thumb_storage_path": "thumbs/a.jpg",
                                   "thumb_cached_at": "2026-09-10T12:00:00Z",
                                   "thumb_source_url": "https://src/a"}})
        self._run(sb, {"1": self._cached()})
        self.assertEqual(self._upserted(sb), [])

    def test_miniatura_diferente_grava_so_ela(self):
        igual = {"thumb_storage_path": "thumbs/a.jpg", "thumb_cached_at": "2026-09-10T12:00:00+00:00",
                 "thumb_source_url": "https://src/a"}
        sb = _FakeSB(thumbs={"1": dict(igual), "2": dict(igual, thumb_storage_path="thumbs/velha.jpg")})
        self._run(sb, {"1": self._cached(), "2": self._cached()})
        self.assertEqual(self._upserted(sb), ["2"])

    def test_anuncio_sem_miniatura_gravada_grava(self):
        sb = _FakeSB(thumbs={})
        self._run(sb, {"1": self._cached()})
        self.assertEqual(self._upserted(sb), ["1"])

    def test_leitura_falhou_grava_todas_como_antes(self):
        sb = _FakeSB(fail_thumb_read=True)
        self._run(sb, {"1": self._cached(), "2": self._cached()})
        self.assertEqual(self._upserted(sb), ["1", "2"])


# ------------------------------------------------------------------ ligação no job

class TestJobEntregaALeituraPrevia(unittest.TestCase):
    """`_persist_data` repassa a leitura prévia a `upsert_ads` no refresh e None na criação.

    A cópia profunda é tirada em `process()` (logo após `get_existing_ads_map`); este teste
    trava o repasse até a gravação. `process()` inteiro não é exercitado aqui.
    """

    def _processor(self):
        from app.services import job_processor

        jp = job_processor.JobProcessor.__new__(job_processor.JobProcessor)
        jp.tracker = mock.MagicMock()
        jp.tracker.heartbeat.return_value = True
        jp.tracker.get_job.return_value = {"status": "processing"}
        jp.user_jwt, jp.user_id, jp._sb = None, "u1", mock.MagicMock()
        return job_processor, jp

    def _persist(self, is_refresh, existing):
        job_processor, jp = self._processor()
        repo = mock.MagicMock()
        repo.upsert_pack.return_value = "p-novo"
        repo.get_pack.return_value = None
        with mock.patch.object(job_processor, "supabase_repo", repo),              mock.patch.object(job_processor, "spawn_pack_background_tasks", mock.MagicMock()),              mock.patch.object(jp, "_check_if_cancelled", return_value=False):
            try:
                jp._persist_data(
                    "job-1", {"name": "Pack X"}, [{"ad_id": "1", "ad_name": "AD 1"}],
                    is_refresh, "p1" if is_refresh else None, existing_ads_map=existing,
                )
            except Exception:
                pass  # o resto da persistência não importa aqui; só o repasse
        self.assertTrue(repo.upsert_ads.called, "upsert_ads não foi chamado")
        return repo.upsert_ads.call_args.kwargs.get("existing_ads_map")

    def test_refresh_repassa_a_leitura_previa(self):
        snap = {"1": {"ad_id": "1"}}
        self.assertIs(self._persist(True, snap), snap)

    def test_criacao_de_pack_nao_recebe_leitura(self):
        self.assertIsNone(self._persist(False, None))


# ------------------------------------------------------------------ miniatura por nome

class TestMiniaturaPorNome(_Base):
    def _thumb_row(self, name):
        return {"ad_name": name, "thumb_storage_path": f"thumbs/{len(name)}.jpg",
                "thumb_cached_at": "2026-09-10T12:00:00+00:00", "thumb_source_url": "https://src"}

    # Desde a 210 a busca é a RPC `cached_thumbs_by_ad_names` (um nome = uma linha, já a do
    # menor ad_id com miniatura; exato e variante de caixa numa ida). O SQL é testado no
    # laboratório (supabase/tests/210_*); aqui, o que o Python faz com ela.

    def _lotes(self, sb):
        return [p for (n, p) in sb.rpcs if n == "cached_thumbs_by_ad_names"]

    def _selects_em_ads(self, sb):
        return [c for c in sb.calls if c[0] == "ads" and c[1] == "select"]

    def test_uma_ida_sem_varredura_e_nomes_com_aspas_e_barra_vao_crus(self):
        nomes = ['VIDEO "DEPOIMENTO" (v2), final', "barra" + chr(92) + "invertida", "  AD A  ", "AD A", ""]
        sb = _FakeSB(ads_by_name=[self._thumb_row(n) for n in nomes[:2]] + [self._thumb_row("AD A")])
        achados = supabase_repo.get_cached_thumbs_by_ad_names("u1", nomes, sb_client=sb)
        self.assertEqual(set(achados), {'video "depoimento" (v2), final', "barra\\invertida", "ad a"})
        self.assertEqual(self._lotes(sb), [{"p_user_id": "u1", "p_ad_names": sorted({n.strip() for n in nomes if n.strip()})}])
        self.assertEqual(self._selects_em_ads(sb), [])

    def test_variante_de_caixa_resolvida_na_mesma_ida(self):
        sb = _FakeSB(ads_by_name=[self._thumb_row("ad espaços extras")])
        achados = supabase_repo.get_cached_thumbs_by_ad_names("u1", ["AD Espaços Extras"], sb_client=sb)
        self.assertEqual(achados["ad espaços extras"].storage_path, "thumbs/17.jpg")
        self.assertEqual(len(self._lotes(sb)), 1)
        self.assertEqual(self._selects_em_ads(sb), [])

    def test_lotes_de_mil_nomes(self):
        nomes = [f"AD {i:04d}" for i in range(2500)]
        sb = _FakeSB(ads_by_name=[self._thumb_row(n) for n in nomes])
        achados = supabase_repo.get_cached_thumbs_by_ad_names("u1", nomes, sb_client=sb)
        self.assertEqual(len(achados), 2500)
        self.assertEqual([len(p["p_ad_names"]) for p in self._lotes(sb)], [1000, 1000, 500])

    def test_lote_grande_que_falha_tenta_de_novo_em_pedacos_de_200(self):
        # Nome sem resposta vira reenvio ao Storage + regravação de ~24 anúncios por nome.
        nomes = [f"AD {i:04d}" for i in range(2500)]
        sb = _FakeSB(ads_by_name=[self._thumb_row(n) for n in nomes], fail_on_name_query={2})
        achados = supabase_repo.get_cached_thumbs_by_ad_names("u1", nomes, sb_client=sb)
        self.assertEqual(len(achados), 2500)
        self.assertEqual([len(p["p_ad_names"]) for p in self._lotes(sb)], [1000, 1000, 500] + [200] * 5)

    def _busca_com_log(self, sb, nomes):
        with self.assertLogs("app.services.supabase_repo", level="INFO") as log:
            achados = supabase_repo.get_cached_thumbs_by_ad_names("u1", nomes, sb_client=sb)
        return achados, "\n".join(log.output)

    def test_pedaco_que_falha_de_novo_fica_sem_resposta_e_os_outros_seguem(self):
        nomes = [f"AD {i:04d}" for i in range(1000)]
        sb = _FakeSB(ads_by_name=[self._thumb_row(n) for n in nomes], fail_on_name_query={1, 2})
        achados, log = self._busca_com_log(sb, nomes)
        self.assertEqual(len(achados), 800)
        self.assertEqual([len(p["p_ad_names"]) for p in self._lotes(sb)], [1000] + [200] * 5)
        self.assertIn("| 200 nomes sem resposta", log)

    def test_lote_pequeno_tambem_tenta_de_novo_uma_vez(self):
        nomes = [f"AD {i:04d}" for i in range(1150)]  # sobra de 150 no segundo lote
        sb = _FakeSB(ads_by_name=[self._thumb_row(n) for n in nomes], fail_on_name_query={2})
        achados = supabase_repo.get_cached_thumbs_by_ad_names("u1", nomes, sb_client=sb)
        self.assertEqual(len(achados), 1150)
        self.assertEqual([len(p["p_ad_names"]) for p in self._lotes(sb)], [1000, 150, 150])

    def test_sem_nenhuma_resposta_falha_em_vez_de_reenviar_o_pack(self):
        # Função ausente (deploy antes da migration), permissão negada, índice inválido: tratar
        # como "nenhum nome tem miniatura" reenviaria o pack inteiro a cada refresh.
        nomes = [f"AD {i:04d}" for i in range(1000)]
        sb = _FakeSB(ads_by_name=[self._thumb_row(n) for n in nomes], fail_on_name_query=range(1, 100))
        with self.assertRaises(RuntimeError):
            supabase_repo.get_cached_thumbs_by_ad_names("u1", nomes, sb_client=sb)
        self.assertEqual([len(p["p_ad_names"]) for p in self._lotes(sb)], [1000] + [200] * 5)

    def test_fila_do_banco_cheia_na_primeira_ida_falha(self):
        nomes = [f"AD {i:04d}" for i in range(2500)]
        sb = _FakeSB(ads_by_name=[self._thumb_row(n) for n in nomes], db_timeout_on_name_query=1)
        with self.assertRaises(RuntimeError):
            supabase_repo.get_cached_thumbs_by_ad_names("u1", nomes, sb_client=sb)
        self.assertEqual(len(self._lotes(sb)), 1)

    def test_fila_do_banco_cheia_depois_devolve_o_que_ja_veio(self):
        nomes = [f"AD {i:04d}" for i in range(2500)]
        sb = _FakeSB(ads_by_name=[self._thumb_row(n) for n in nomes], db_timeout_on_name_query=2)
        achados, log = self._busca_com_log(sb, nomes)
        self.assertEqual(len(achados), 1000)
        self.assertEqual(len(self._lotes(sb)), 2)
        self.assertIn("| 1500 nomes sem resposta | fila do banco cheia", log)

    def test_menor_ad_id_vence_quando_chaves_do_banco_juntam_no_casefold(self):
        # ß/ss: o banco (lower) devolve duas linhas, o Python (casefold) as junta numa chave.
        sb = _FakeSB(ads_by_name=[
            dict(self._thumb_row("STRASSE"), ad_id="1", thumb_storage_path="thumbs/um.jpg"),
            dict(self._thumb_row("straße"), ad_id="9", thumb_storage_path="thumbs/nove.jpg"),
        ])
        achados = supabase_repo.get_cached_thumbs_by_ad_names("u1", ["STRASSE", "straße"], sb_client=sb)
        self.assertEqual(achados["strasse"].storage_path, "thumbs/um.jpg")

    def test_resposta_estranha_vira_vazio(self):
        for data in (None, {}, "x", [None, "x"]):
            sb = _FakeSB()
            with mock.patch.object(_Rpc, "_cached_thumbs_by_ad_names", lambda self, d=data: d):
                self.assertEqual(supabase_repo.get_cached_thumbs_by_ad_names("u1", ["AD A"], sb_client=sb), {})


# ------------------------------------------------------------------ conferência no Storage

class TestConferenciaNoStorageEmParalelo(unittest.TestCase):
    def test_confere_em_paralelo_e_uma_vez_por_chave(self):
        import threading
        import time as _time

        from app.services import background_tasks as bt

        ativos = {"agora": 0, "max": 0}
        chamadas = []
        trava = threading.Lock()

        def classify(cached, *, pack_id, thumb_key):
            with trava:
                chamadas.append(thumb_key)
                ativos["agora"] += 1
                ativos["max"] = max(ativos["max"], ativos["agora"])
            _time.sleep(0.03)
            with trava:
                ativos["agora"] -= 1
            return "missing_object" if thumb_key == "k3" else "valid"

        existentes = {f"k{i}": object() for i in range(16)}
        chaves = [f"k{i}" for i in range(16)] + ["k1", "k2", "sem-cache"]
        status = bt._validate_existing_cached_thumbs(existentes, chaves, pack_id="p", classify=classify)

        self.assertEqual(sorted(chamadas), sorted(existentes))      # uma vez por chave; sem-cache fora
        self.assertEqual(status["k3"], "missing_object")
        self.assertEqual(status["k0"], "valid")
        self.assertGreater(ativos["max"], 1)                         # de fato em paralelo
        self.assertLessEqual(ativos["max"], bt.THUMB_VALIDATION_MAX_WORKERS)


if __name__ == "__main__":
    unittest.main()
