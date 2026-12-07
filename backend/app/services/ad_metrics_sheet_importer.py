from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from app.core.supabase_client import get_supabase_for_user, get_supabase_service
from app.core.supabase_retry import with_postgrest_retry
from app.services import sheet_column_mappings
from app.services.google_sheets_service import fetch_all_rows, get_spreadsheet_name, GoogleSheetsError
from app.services.google_errors import (
    GOOGLE_TOKEN_EXPIRED,
    GOOGLE_SHEETS_ERROR,
)

logger = logging.getLogger(__name__)


class AdMetricsImportCancelled(Exception):
    """Exceção lançada quando a importação é cancelada pelo usuário."""
    pass


class AdMetricsImportError(Exception):
    """Erro de importação de métricas de anúncios."""
    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.code = code


def _parse_date(value: str, date_format: str | None = None) -> str | None:
    """
    Converte a data da planilha para YYYY-MM-DD usando o formato especificado pelo usuário.
    
    Args:
        value: String com a data (pode conter hora, ex: "DD/MM/YYYY HH:mm")
        date_format: Formato esperado ('DD/MM/YYYY' ou 'MM/DD/YYYY')
    
    Retorna:
        Data no formato YYYY-MM-DD ou None se não conseguir parsear
    """
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None

    # Limpar caracteres invisíveis e espaços extras
    text = ' '.join(text.split())  # Normaliza espaços múltiplos em um único espaço
    
    # Extrair parte da data (antes do espaço se houver hora)
    date_part = text.split()[0] if " " in text else text
    
    # Mapear formatos do usuário para strptime
    format_map = {
        'DD/MM/YYYY': '%d/%m/%Y',
        'MM/DD/YYYY': '%m/%d/%Y',
    }
    
    # Se formato foi especificado, usar diretamente (muito mais rápido!)
    if date_format and date_format in format_map:
        fmt = format_map[date_format]
        
        # Se tem hora, tentar formatos com hora primeiro
        if " " in text:
            # Tentar formatos com hora: "DD/MM/YYYY HH:mm" ou "DD/MM/YYYY HH:mm:ss"
            # Também tentar com separador de hora diferente (ex: "17:06" ou "17.06")
            for time_suffix in [" %H:%M", " %H:%M:%S", " %H.%M", " %H.%M.%S"]:
                try:
                    dt = datetime.strptime(text, fmt + time_suffix)
                    return dt.strftime("%Y-%m-%d")
                except ValueError:
                    continue
        
        # Tentar apenas a data (sem hora)
        try:
            # Pegar apenas os primeiros 10 caracteres (DD/MM/YYYY ou MM/DD/YYYY)
            if len(date_part) >= 10:
                dt = datetime.strptime(date_part[:10], fmt)
            else:
                dt = datetime.strptime(date_part, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            logger.warning(f"[AD_METRICS_IMPORT] Erro ao parsear data '{text}' com formato '{date_format}'")
            # DEBUG: Logar mais detalhes para ajudar no debug
            logger.debug(f"[AD_METRICS_IMPORT] DEBUG - date_part: '{date_part}', len: {len(date_part)}, fmt: '{fmt}'")
            return None
    
    # Fallback: se não tiver formato especificado, tentar formatos comuns
    # (isso não deveria acontecer se o usuário configurou corretamente)
    formats_to_try = [
        '%d/%m/%Y',  # DD/MM/YYYY
        '%m/%d/%Y',  # MM/DD/YYYY
        '%Y-%m-%d',  # YYYY-MM-DD
    ]
    
    if " " in text:
        for fmt in formats_to_try:
            for time_suffix in [" %H:%M", " %H:%M:%S", " %H.%M", " %H.%M.%S"]:
                try:
                    dt = datetime.strptime(text, fmt + time_suffix)
                    return dt.strftime("%Y-%m-%d")
                except ValueError:
                    continue
    
    for fmt in formats_to_try:
        try:
            if len(date_part) >= 10:
                dt = datetime.strptime(date_part[:10], fmt)
            else:
                dt = datetime.strptime(date_part, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    
    return None


def _to_float_or_none(value: str | None) -> float | None:
    """
    Converte string para float ou retorna None.
    Suporta formatos europeu (1.000,50) e americano (1,000.50).
    """
    if value is None:
        return None
    text = str(value).strip().replace(" ", "")
    if text == "":
        return None
    text = text.lstrip("$€£R$")
    last_comma = text.rfind(",")
    last_period = text.rfind(".")
    if last_comma >= 0 and last_period >= 0:
        if last_comma > last_period:
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif last_comma >= 0:
        parts = text.split(",")
        if len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) <= 3:
            text = text.replace(",", "")
        else:
            text = text.replace(",", ".")
    elif last_period >= 0:
        parts = text.split(".")
        if len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) <= 3:
            text = text.replace(".", "")
    try:
        return float(text)
    except ValueError:
        return None


def _sanitize_ad_id(ad_id: str | None) -> str | None:
    """Remove caracteres inválidos e valida formato do ad_id."""
    if not ad_id:
        return None
    cleaned = str(ad_id).strip()
    if not cleaned:
        return None
    return cleaned


def _validate_numeric(value: float | None, min_val: float | None = None, max_val: float | None = None) -> float | None:
    """Valida e limita valores numéricos."""
    if value is None:
        return None
    if min_val is not None and value < min_val:
        logger.debug(f"Valor {value} abaixo do mínimo {min_val}, usando None")
        return None
    if max_val is not None and value > max_val:
        logger.debug(f"Valor {value} acima do máximo {max_val}, usando None")
        return None
    return value


def _load_sheet_config(sb: Any, integration_id: str, user_id: str) -> Dict[str, Any]:
    """Carrega configuração da integração em ad_sheet_integrations."""
    res = (
        sb.table("ad_sheet_integrations")
        .select(
            "id, spreadsheet_id, worksheet_title, ad_id_column, date_column, "
            "leadscore_column, date_format, pack_id, connection_id, spreadsheet_name, "
            "spreadsheet_renamed_from, "
            "ad_id_column_index, date_column_index, leadscore_column_index"
        )
        .eq("id", integration_id)
        .eq("owner_id", user_id)
        .limit(1)
        .execute()
    )
    if not res.data:
        raise AdMetricsImportError("Configuração de integração não encontrada.")
    cfg = dict(res.data[0])
    # 140: colunas vinculadas além do leadscore (lista vazia quando não há)
    cfg["column_mappings"] = sheet_column_mappings.list_for_integrations(sb, [integration_id]).get(str(integration_id), [])
    return cfg


def _fetch_and_parse_sheet(
    user_jwt: str,
    user_id: str,
    spreadsheet_id: str,
    worksheet_title: str,
    connection_id: Optional[str],
) -> tuple[List[str], List[List[str]], Dict[str, int]]:
    """Busca dados da planilha e retorna headers, rows e name_to_idx."""
    headers, rows = fetch_all_rows(
        user_jwt=user_jwt,
        user_id=user_id,
        spreadsheet_id=spreadsheet_id,
        worksheet_title=worksheet_title,
        connection_id=connection_id,
    )
    if not headers:
        raise AdMetricsImportError("Planilha sem header (linha 1 vazia).")
    name_to_idx: Dict[str, int] = {}
    for idx, h in enumerate(headers):
        key = str(h).strip()
        if key and key not in name_to_idx:
            name_to_idx[key] = idx
    return headers, rows, name_to_idx


def _parse_and_aggregate_rows(
    rows: List[List[str]],
    ad_id_idx: Optional[int],
    date_idx: Optional[int],
    leadscore_idx: Optional[int],
    date_format: str,
    check_cancelled: Optional[Callable[[], bool]],
    collector: Optional[sheet_column_mappings.HistogramCollector] = None,
) -> tuple[Dict[tuple[str, str], Dict[str, Any]], int, int]:
    """Parse e agrega linhas por (ad_id, date). Retorna aggregated_data, processed, skipped_invalid.

    `collector` (140): acumula os histogramas das colunas vinculadas para as MESMAS
    linhas que entram no leadscore. Uma célula ruim numa coluna vinculada é pulada e
    contada pelo collector; nunca invalida a linha nem derruba o sync.
    """
    aggregated_data = defaultdict(lambda: {'leadscore_values': [], 'row_count': 0})
    processed = 0
    skipped_invalid = 0
    skipped_empty_rows = 0
    parse_warnings_logged = 0

    def safe_get(values: List[str], idx: int | None) -> str | None:
        if idx is None:
            return None
        if idx < 0 or idx >= len(values):
            return None
        return values[idx]

    def _is_blank(value: str | None) -> bool:
        return value is None or str(value).strip() == ""

    for row in rows:
        processed += 1
        if processed % 1000 == 0:
            logger.info(f"[AD_METRICS_IMPORT] Processadas {processed}/{len(rows)} linhas...")
            if check_cancelled and check_cancelled():
                raise AdMetricsImportCancelled("Importação cancelada pelo usuário")

        ad_id_raw = safe_get(row, ad_id_idx)
        date_raw = safe_get(row, date_idx)
        leadscore_raw = safe_get(row, leadscore_idx)

        # Linha totalmente vazia (típico de trailing rows da planilha): pula silenciosamente.
        if _is_blank(ad_id_raw) and _is_blank(date_raw) and _is_blank(leadscore_raw):
            skipped_empty_rows += 1
            continue

        ad_id = _sanitize_ad_id(ad_id_raw)
        if not ad_id:
            skipped_invalid += 1
            continue

        date_norm = _parse_date(date_raw or "", date_format)
        if not date_norm:
            if parse_warnings_logged < 10:
                logger.warning(f"[AD_METRICS_IMPORT] Falha ao parsear data para ad_id={ad_id}: '{date_raw}'")
                parse_warnings_logged += 1
            skipped_invalid += 1
            continue

        if not re.match(r'^\d{4}-\d{2}-\d{2}$', date_norm):
            skipped_invalid += 1
            continue

        leadscore_val = _validate_numeric(_to_float_or_none(leadscore_raw), min_val=0)
        if leadscore_val is None:
            skipped_invalid += 1
            continue

        key = (ad_id, date_norm)
        aggregated_data[key]['row_count'] += 1
        if leadscore_val is not None:
            aggregated_data[key]['leadscore_values'].append(leadscore_val)
        if collector is not None:
            collector.add_row(key, row)

    if skipped_empty_rows:
        logger.info(f"[AD_METRICS_IMPORT] Linhas vazias ignoradas silenciosamente: {skipped_empty_rows}")

    return aggregated_data, processed, skipped_invalid


def _build_final_data_and_groups(
    aggregated_data: Dict[tuple[str, str], Dict[str, Any]],
    collector: Optional[sheet_column_mappings.HistogramCollector] = None,
) -> tuple[Dict[str, Dict[str, Any]], Dict[tuple, List[str]], List[Dict[str, Any]]]:
    """Constrói final_data e updates_by_values para o RPC.

    140: cada anúncio-dia leva também `custom_hist`, o objeto COMPLETO dos histogramas
    das colunas vinculadas. Sempre enviado (`{}` quando a linha não tem valor nenhum ou
    quando não há vínculo): é assim que um vínculo excluído some da linha no próximo
    sync, sem purge (o RPC grava NULL para `{}`). Ids com o mesmo par
    (leadscore_values, custom_hist) viajam no mesmo item.
    """
    invalid = collector.invalid_mappings() if collector is not None else {}
    final_data: Dict[str, Dict[str, Any]] = {}
    for (ad_id, date), agg in aggregated_data.items():
        metric_id = f"{date}-{ad_id}"
        leadscore_values = agg['leadscore_values'] if agg['leadscore_values'] else None
        if leadscore_values:
            leadscore_values = [round(v, 6) for v in leadscore_values]
        custom_hist = collector.histogram_for((ad_id, date), invalid) if collector is not None else {}
        final_data[metric_id] = {
            'id': metric_id,
            'ad_id': ad_id,
            'date': date,
            'leadscore_values': leadscore_values,
            'custom_hist': custom_hist,
            'lead_count': agg['row_count'],
        }

    updates_by_values: Dict[tuple, List[str]] = defaultdict(list)
    for metric_id, data in final_data.items():
        leadscore_vals = data.get('leadscore_values')
        leadscore_key = tuple(leadscore_vals) if leadscore_vals else None
        custom_key = json.dumps(data.get('custom_hist') or {}, sort_keys=True, separators=(",", ":"))
        value_key = (leadscore_key, custom_key)
        updates_by_values[value_key].append(metric_id)

    rpc_updates = []
    for (leadscore_key, custom_key), ids_batch in updates_by_values.items():
        update_item: Dict[str, Any] = {"ids": ids_batch}
        if leadscore_key is not None:
            update_item["leadscore_values"] = list(leadscore_key)
        update_item["custom_hist"] = json.loads(custom_key)
        rpc_updates.append(update_item)

    return final_data, updates_by_values, rpc_updates


def _execute_batch_update(
    sb: Any,
    user_id: str,
    pack_id: Optional[str],
    rpc_updates: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Executa RPC batch_update_ad_metrics_enrichment em lotes e agrega o resultado."""
    if not rpc_updates:
        return {
            "status": "success",
            "total_groups_processed": 0,
            "total_rows_updated": 0,
            "total_rows_changed": 0,
            "total_ids_sent": 0,
            "ids_not_found_count": 0,
            "ids_out_of_pack_count": 0,
        }

    batch_size = 400
    max_attempts = 3
    total_batches = (len(rpc_updates) + batch_size - 1) // batch_size

    aggregated = {
        "status": "success",
        "total_groups_processed": 0,
        "total_rows_updated": 0,
        "total_rows_changed": 0,
        "total_ids_sent": 0,
        "ids_not_found_count": 0,
        "ids_out_of_pack_count": 0,
    }

    for i in range(0, len(rpc_updates), batch_size):
        batch = rpc_updates[i:i + batch_size]
        batch_num = (i // batch_size) + 1
        last_error: Optional[Exception] = None

        for attempt in range(1, max_attempts + 1):
            try:
                # with_postgrest_retry cobre falhas transient de rede (HTTP/2 drops, RemoteProtocolError).
                # O retry manual abaixo cobre timeouts do RPC (resposta lógica do servidor).
                result = with_postgrest_retry(
                    f"batch_update_ad_metrics_enrichment[batch={batch_num}/{total_batches}]",
                    lambda: sb.rpc(
                        "batch_update_ad_metrics_enrichment",
                        {
                            "p_user_id": user_id,
                            "p_updates": batch,
                            "p_pack_id": pack_id,
                        },
                    ).execute(),
                )

                if not result.data:
                    raise AdMetricsImportError("RPC de atualizacao nao retornou dados.")

                rpc_result = result.data
                if rpc_result.get("status") == "error":
                    raise AdMetricsImportError(
                        f"Erro na atualizacao em lote: {rpc_result.get('error_message', 'Erro desconhecido')}"
                    )

                aggregated["total_groups_processed"] += int(rpc_result.get("total_groups_processed") or 0)
                aggregated["total_rows_updated"] += int(rpc_result.get("total_rows_updated") or 0)
                # 211: casadas (acima) x de fato regravadas. Antes da 211 a RPC nao manda: = casadas.
                aggregated["total_rows_changed"] += int(rpc_result.get("total_rows_changed", rpc_result.get("total_rows_updated")) or 0)
                aggregated["total_ids_sent"] += int(rpc_result.get("total_ids_sent") or 0)
                aggregated["ids_not_found_count"] += int(rpc_result.get("ids_not_found_count") or 0)
                aggregated["ids_out_of_pack_count"] += int(rpc_result.get("ids_out_of_pack_count") or 0)

                if batch_num % 5 == 0 or batch_num == total_batches:
                    logger.info(
                        "[AD_METRICS_IMPORT] RPC batch %d/%d concluido (%d grupos)",
                        batch_num,
                        total_batches,
                        len(batch),
                    )
                last_error = None
                break
            except Exception as e:
                last_error = e
                error_text = str(e).lower()
                is_timeout = "timed out" in error_text or "timeout" in error_text
                if is_timeout and attempt < max_attempts:
                    logger.warning(
                        "[AD_METRICS_IMPORT] Timeout no RPC batch %d/%d (tentativa %d/%d). Retentando...",
                        batch_num,
                        total_batches,
                        attempt,
                        max_attempts,
                    )
                    continue
                break

        if last_error is not None:
            raise AdMetricsImportError(
                f"Falha no RPC batch {batch_num}/{total_batches}: {last_error}"
            ) from last_error

    return aggregated

def _refresh_spreadsheet_name(sb, user_jwt, user_id, integration_id, cfg, sheet_cache=None):
    """Reconfere o nome da planilha na origem. Devolve o nome ANTIGO se mudou.

    POR QUE IMPORTA
    ---------------
    O nome era gravado uma vez, na criacao do vinculo, e nunca mais. Renomear a
    planilha no Drive nao chegava aqui — o app seguia mostrando o nome velho.
    Isso e pior do que parece: renomear costuma acompanhar uma TROCA de natureza
    da planilha (o conteudo antigo e apagado e outro entra no lugar). Quem
    esquece que aquele arquivo ainda esta ligado a um pack antigo sincroniza e
    leva dados de outro funil para dentro dele.

    Nao bloqueia nada e nao e alarme sozinho: renomear planilha e rotina. O que
    o sync faz e (a) passar a mostrar o nome certo no card do pack e (b) juntar
    a renomeacao ao diagnostico quando o sync tambem nao casou nada — aí os dois
    sinais juntos contam a historia toda.

    Best-effort de proposito: falha aqui nunca derruba o sync. Se o Drive nao
    responder, o nome fica como estava e a importacao segue.
    """
    stored = cfg.get("spreadsheet_name")
    spreadsheet_id = cfg.get("spreadsheet_id")
    if not spreadsheet_id:
        return None
    name_key = ("name", spreadsheet_id, cfg.get("connection_id"))
    if sheet_cache is not None and name_key in sheet_cache:
        current = sheet_cache[name_key]
    else:
        try:
            current = get_spreadsheet_name(
                user_jwt=user_jwt,
                user_id=user_id,
                spreadsheet_id=spreadsheet_id,
                connection_id=cfg.get("connection_id"),
            )
        except Exception as e:
            logger.warning("[AD_METRICS_IMPORT] Nao foi possivel reconferir o nome da planilha: %s", e)
            return None
        if sheet_cache is not None:
            sheet_cache[name_key] = current

    # None = 404/sem acesso. Nao sobrescrever com vazio: o nome guardado ainda e
    # a melhor informacao que temos, e a leitura da planilha falharia adiante.
    if not current or current == stored:
        return None

    logger.info(
        "[AD_METRICS_IMPORT] Planilha renomeada na origem: '%s' -> '%s' (integracao %s)",
        stored, current, integration_id,
    )
    # 147/148: a marca sobrevive ao sync e alimenta o aviso no card do pack, e
    # guarda sempre o nome imediatamente ANTERIOR — o aviso responde "o que
    # mudou desde a ultima vez que olhei?", nao "como se chamava no inicio".
    payload = {"spreadsheet_name": current}
    if stored:
        payload["spreadsheet_renamed_from"] = stored

    try:
        sb.table("ad_sheet_integrations").update(payload).eq(
            "id", integration_id
        ).eq("owner_id", user_id).execute()
    except Exception as e:
        logger.warning("[AD_METRICS_IMPORT] Falha ao gravar o novo nome da planilha: %s", e)
        return stored

    cfg["spreadsheet_name"] = current
    if "spreadsheet_renamed_from" in payload:
        cfg["spreadsheet_renamed_from"] = payload["spreadsheet_renamed_from"]
    return stored


def _persist_integration_status(sb, integration_id, user_id, stats):
    """Carimba o resultado do sync na integracao. Falha aqui e critica.

    `last_sync_status` ganha um terceiro valor alem de success/failed: "warning"
    — o sync rodou inteiro e nao aplicou nada. Sem ele o desencontro sumia
    entre um sync e outro, porque a integracao dizia "success" do mesmo jeito.

    `last_successful_sync_at` so avanca quando algo entrou de fato. Ele nao e
    so um rotulo: e o carimbo de frescor que o front usa para decidir se o
    cache de MQL/CPMQL precisa ser refeito (lib/utils/packsFreshness.ts). Mover
    o carimbo sem ter mudado uma linha sequer invalidaria cache a toa.
    """
    from datetime import datetime as dt, timezone as tz

    now_iso = dt.now(tz.utc).isoformat(timespec="seconds")
    applied_rows = stats.get("updated_rows", 0) > 0
    payload = {
        "last_synced_at": now_iso,
        "last_sync_status": "success" if applied_rows else "warning",
        "updated_at": now_iso,
    }
    if applied_rows:
        payload["last_successful_sync_at"] = now_iso
        # 147: sync que APLICOU linhas depois da renomeacao e a prova de que o
        # conteudo novo casa com este pack — o aviso ja cumpriu o papel dele.
        # Num sync que nao aplicou nada a marca fica: renomeacao + nenhuma linha
        # e exatamente a combinacao que conta a historia do arquivo trocado.
        payload["spreadsheet_renamed_from"] = None
    try:
        sb.table("ad_sheet_integrations").update(payload).eq("id", integration_id).eq(
            "owner_id", user_id
        ).execute()
        stats["integration_status_updated"] = True
    except Exception as e:
        logger.error(
            "[AD_METRICS_IMPORT] Falha crítica ao atualizar status da integração %s: %s",
            integration_id,
            e,
        )
        stats["integration_status_updated"] = False
        raise AdMetricsImportError(
            f"Atualização de leadscore concluída, mas falha ao persistir status da integração. "
            f"Por favor, tente novamente. Detalhe: {e}"
        ) from e


def _fetch_pack_window(sb, pack_id, user_id):
    """Janela do pack (date_start, date_stop, name) — só para explicar o desencontro.

    Consulta deliberadamente atrasada: no caminho feliz ninguém pergunta o
    periodo do pack, e um sync que aplicou linhas nao paga por ela.
    """
    try:
        res = (
            sb.table("packs")
            .select("date_start, date_stop, name")
            .eq("id", pack_id)
            .limit(1)
            .execute()
        )
        if res.data:
            row = res.data[0]
            return str(row.get("date_start") or ""), str(row.get("date_stop") or ""), row.get("name")
    except Exception as e:
        logger.warning("[AD_METRICS_IMPORT] Falha ao ler janela do pack %s: %s", pack_id, e)
    return None


def _br(iso_date):
    """YYYY-MM-DD -> DD/MM/YYYY. Devolve a entrada quando nao reconhece."""
    try:
        y, m, d = str(iso_date).split("-")
        return f"{d}/{m}/{y}"
    except Exception:
        return str(iso_date)


def _classify_sync_outcome(
    sb,
    user_id,
    pack_id,
    total_updated,
    unique_pairs,
    sheet_date_min,
    sheet_date_max,
    ids_not_found_count,
    ids_out_of_pack_count,
):
    """Traduz o resultado do sync em sucesso / aviso / planilha vazia.

    POR QUE UM TERCEIRO ESTADO
    --------------------------
    "0 linhas atualizadas" nao e um erro (nada quebrou) nem um sucesso (nada
    entrou). Sem esse estado a tela dizia "Importacao concluida com sucesso!
    Nenhuma atualizacao necessaria" — a frase mais tranquilizadora possivel
    para o pior resultado possivel. O leadscore fica parado enquanto a planilha
    aponta para outro periodo, e nada na tela denuncia isso.

    Estados:
      success — aplicou pelo menos uma linha.
      empty   — a planilha nao tem nenhum par (ad_id, data) valido. Caso
                legitimo (planilha nova, ainda vazia): informa, nao alarma.
      no_match — havia pares validos e nenhum entrou. E aqui que mora o
                erro silencioso.
    """
    if total_updated > 0:
        return {"sync_outcome": "success", "outcome_reason": None, "outcome_message": None}

    if unique_pairs <= 0:
        return {
            "sync_outcome": "empty",
            "outcome_reason": "empty_sheet",
            "outcome_message": (
                "A planilha nao tem nenhuma linha valida (ad_id + data + leadscore). "
                "Nada foi aplicado."
            ),
        }

    not_found = ids_not_found_count or 0
    out_of_pack = ids_out_of_pack_count or 0

    # Fora do pack domina: ou as datas nao se cruzam, ou os anuncios sao de outro pack.
    if out_of_pack >= not_found and pack_id:
        window = _fetch_pack_window(sb, pack_id, user_id)
        if window and window[0] and window[1] and sheet_date_min and sheet_date_max:
            pack_start, pack_stop, _pack_name = window
            # Datas em ISO (YYYY-MM-DD) comparam corretamente como string.
            overlaps = sheet_date_min <= pack_stop and sheet_date_max >= pack_start
            if not overlaps:
                return {
                    "sync_outcome": "no_match",
                    "outcome_reason": "date_range_disjoint",
                    "outcome_message": (
                        f"Nenhuma linha foi aplicada: a planilha tem dados de "
                        f"{_br(sheet_date_min)} a {_br(sheet_date_max)} e o pack cobre "
                        f"{_br(pack_start)} a {_br(pack_stop)} — nao ha nenhum dia em comum. "
                        f"Confira se a planilha esta vinculada ao pack certo."
                    ),
                    "sheet_date_min": sheet_date_min,
                    "sheet_date_max": sheet_date_max,
                    "pack_date_start": pack_start,
                    "pack_date_stop": pack_stop,
                }
            return {
                "sync_outcome": "no_match",
                "outcome_reason": "ads_out_of_pack",
                "outcome_message": (
                    "Nenhuma linha foi aplicada: as datas da planilha batem com o periodo do "
                    "pack, mas os anuncios da planilha nao pertencem a este pack. "
                    "Confira se a planilha esta vinculada ao pack certo."
                ),
                "sheet_date_min": sheet_date_min,
                "sheet_date_max": sheet_date_max,
                "pack_date_start": pack_start,
                "pack_date_stop": pack_stop,
            }
        return {
            "sync_outcome": "no_match",
            "outcome_reason": "ads_out_of_pack",
            "outcome_message": (
                "Nenhuma linha foi aplicada: os pares (anuncio, data) da planilha nao "
                "pertencem a este pack. Confira se a planilha esta vinculada ao pack certo."
            ),
            "sheet_date_min": sheet_date_min,
            "sheet_date_max": sheet_date_max,
        }

    # Nao encontrados domina: o par (ad_id, data) nao existe em ad_metrics.
    return {
        "sync_outcome": "no_match",
        "outcome_reason": "ids_not_found",
        "outcome_message": (
            "Nenhuma linha foi aplicada: os IDs de anuncio da planilha nao foram "
            "encontrados nos dados importados. Confira se a coluna de ID esta correta e "
            "se o pack ja foi atualizado com o periodo da planilha."
        ),
        "sheet_date_min": sheet_date_min,
        "sheet_date_max": sheet_date_max,
    }


def run_ad_metrics_sheet_import(
    user_jwt: Optional[str],
    user_id: str,
    integration_id: str,
    check_cancelled: Optional[Callable[[], bool]] = None,
    on_stage_change: Optional[Callable[[str], None]] = None,
    sheet_cache: Optional[Dict[Any, Any]] = None,
) -> Dict[str, Any]:
    """
    Lê a planilha configurada em ad_sheet_integrations e aplica enriquecimento em ad_metrics.

    `sheet_cache`: dicionário compartilhado entre importações do MESMO job (sync em
    massa). N packs ligados ao mesmo arquivo e aba leem a planilha uma vez e conferem
    o nome no Drive uma vez — antes eram N leituras do arquivo inteiro. A chave da
    leitura é (arquivo, aba, conexão): conexão diferente pode enxergar outra coisa.

    Estratégia:
    1. Ler planilha (cada linha = 1 lead)
    2. Agregar leads por (ad_id, date) → array de leadscores [24, 100, 80, 19]
    3. Construir IDs: f"{date}-{ad_id}" (chave primária de ad_metrics)
    4. Agrupar por valores similares e enviar tudo ao RPC batch_update_ad_metrics_enrichment
       O filtro de pack (quando aplicável) é aplicado diretamente no WHERE do UPDATE.
    """
    # jwt None => sync disparado por convidado: roda no silo do DONO via
    # service role (P3.3b). _load_sheet_config escopa por owner_id=user_id.
    sb = get_supabase_service() if user_jwt is None else get_supabase_for_user(user_jwt)

    cfg = _load_sheet_config(sb, integration_id, user_id)
    spreadsheet_id = cfg.get("spreadsheet_id")
    worksheet_title = cfg.get("worksheet_title")
    ad_id_col_name = cfg.get("ad_id_column")
    date_col_name = cfg.get("date_column")
    leadscore_col_name = cfg.get("leadscore_column")
    date_format = cfg.get("date_format")
    pack_id = cfg.get("pack_id")
    connection_id = cfg.get("connection_id")
    ad_id_col_idx = cfg.get("ad_id_column_index")
    date_col_idx = cfg.get("date_column_index")
    leadscore_col_idx = cfg.get("leadscore_column_index")

    if not date_format or date_format not in ("DD/MM/YYYY", "MM/DD/YYYY"):
        raise AdMetricsImportError(
            "Formato de data não configurado ou inválido. "
            "Por favor, configure o formato de data no passo de seleção de colunas."
        )
    if not spreadsheet_id or not worksheet_title:
        raise AdMetricsImportError("Configuração de planilha inválida.")

    # Antes de ler: o arquivo ainda se chama o que a gente acha que ele se chama?
    renamed_from = _refresh_spreadsheet_name(sb, user_jwt, user_id, integration_id, cfg, sheet_cache)

    if on_stage_change:
        on_stage_change("lendo_planilha")
    read_key = ("rows", spreadsheet_id, worksheet_title, connection_id)
    try:
        if sheet_cache is not None and read_key in sheet_cache:
            headers, rows, name_to_idx = sheet_cache[read_key]
        else:
            headers, rows, name_to_idx = _fetch_and_parse_sheet(
                user_jwt, user_id, spreadsheet_id, worksheet_title, connection_id
            )
            if sheet_cache is not None:
                sheet_cache[read_key] = (headers, rows, name_to_idx)
    except GoogleSheetsError as e:
        error_message = e.message if hasattr(e, 'message') else str(e)
        error_code = getattr(e, 'code', None)
        if error_code == GOOGLE_TOKEN_EXPIRED:
            raise AdMetricsImportError(
                f"Token do Google expirado ou revogado. Por favor, reconecte sua conta Google. ({error_message})",
                code=GOOGLE_TOKEN_EXPIRED,
            )
        raise AdMetricsImportError(error_message, code=error_code)
    except Exception as e:
        logger.exception("[AD_METRICS_IMPORT] Erro inesperado ao ler planilha")
        raise AdMetricsImportError("Erro ao ler planilha do Google.") from e

    if check_cancelled and check_cancelled():
        logger.info("[AD_METRICS_IMPORT] ⛔ Importação cancelada pelo usuário após ler planilha")
        raise AdMetricsImportCancelled("Importação cancelada pelo usuário")

    def col_idx(col_name: str | None, explicit_index: int | None) -> int | None:
        """Usa índice explícito quando definido (headers duplicados), senão resolve por nome."""
        if explicit_index is not None:
            return explicit_index
        return name_to_idx.get(str(col_name).strip()) if col_name else None

    ad_id_idx = col_idx(ad_id_col_name, cfg.get("ad_id_column_index"))
    date_idx = col_idx(date_col_name, cfg.get("date_column_index"))
    leadscore_idx = col_idx(leadscore_col_name, cfg.get("leadscore_column_index"))
    if ad_id_idx is None or date_idx is None:
        raise AdMetricsImportError(
            "Colunas de ad_id ou data não encontradas no header da planilha."
        )
    if leadscore_idx is None:
        raise AdMetricsImportError(
            "Coluna de Leadscore não encontrada no header da planilha."
        )

    # 140: colunas vinculadas, achadas pelo NOME do cabeçalho nesta leitura (a posição
    # gravada só desempata repetidos). Cabeçalho que sumiu deixa a coluna fora deste
    # sync, com o motivo no relatório — nunca lê a coluna vizinha calado.
    collector = sheet_column_mappings.HistogramCollector(cfg.get("column_mappings") or [], headers=headers)
    if collector.enabled:
        logger.info(
            "[AD_METRICS_IMPORT] %d coluna(s) vinculada(s): %s",
            len(collector.mappings),
            ", ".join(f"{m.get('label')} ({m.get('kind')}, col {m.get('column_index')})" for m in collector.mappings),
        )

    if on_stage_change:
        on_stage_change("processando_dados")
    aggregated_data, processed, skipped_invalid = _parse_and_aggregate_rows(
        rows, ad_id_idx, date_idx, leadscore_idx, date_format, check_cancelled, collector
    )

    if not aggregated_data:
        logger.warning("[AD_METRICS_IMPORT] Nenhum dado válido para processar após agregação")
        empty_stats = {
            "processed_rows": processed,
            "unique_ad_date_pairs": 0,
            "leads_aggregated": 0,
            "updated_rows": 0,
            "skipped_no_match": 0,
            "skipped_invalid": skipped_invalid,
        }
        empty_stats["spreadsheet_renamed_from"] = renamed_from
        empty_stats["spreadsheet_name"] = cfg.get("spreadsheet_name")
        empty_stats.update(
            _classify_sync_outcome(
                sb, user_id, pack_id,
                total_updated=0, unique_pairs=0,
                sheet_date_min=None, sheet_date_max=None,
                ids_not_found_count=0, ids_out_of_pack_count=0,
            )
        )
        # Antes este ramo saia sem tocar na integracao: uma planilha vazia deixava
        # `last_synced_at` congelado para sempre, como se o sync nunca tivesse rodado.
        _persist_integration_status(sb, integration_id, user_id, empty_stats)
        return empty_stats

    unique_ad_ids_set = set(ad_id for ad_id, _ in aggregated_data.keys())
    unique_dates_set = set(date for _, date in aggregated_data.keys())
    final_data, updates_by_values, rpc_updates = _build_final_data_and_groups(aggregated_data, collector)
    custom_report = collector.report() if collector.enabled else {}
    for mid, info in custom_report.items():
        if info.get("invalid_reason"):
            logger.warning("[AD_METRICS_IMPORT] Coluna vinculada '%s' ignorada: %s", info.get("label"), info["invalid_reason"])
        elif info.get("skipped"):
            logger.info("[AD_METRICS_IMPORT] Coluna vinculada '%s': %d valores, %d células inválidas puladas",
                        info.get("label"), info.get("values", 0), info.get("skipped", 0))

    logger.info(f"[AD_METRICS_IMPORT] {len(final_data)} IDs únicos gerados para atualização")
    logger.info(f"[AD_METRICS_IMPORT] Estatísticas de agregação:")
    logger.info(f"[AD_METRICS_IMPORT]   - Ad IDs únicos na planilha: {len(unique_ad_ids_set)}")
    logger.info(f"[AD_METRICS_IMPORT]   - Datas únicas na planilha: {len(unique_dates_set)}")
    if unique_dates_set:
        logger.info(f"[AD_METRICS_IMPORT]   - Range de datas: {min(unique_dates_set)} até {max(unique_dates_set)}")
    if pack_id:
        logger.info(f"[AD_METRICS_IMPORT] Integração vinculada ao pack_id={pack_id} — filtro será aplicado no RPC")

    if check_cancelled and check_cancelled():
        logger.info("[AD_METRICS_IMPORT] ⛔ Importação cancelada pelo usuário antes de iniciar atualizações")
        raise AdMetricsImportCancelled("Importação cancelada pelo usuário")

    if on_stage_change:
        on_stage_change("persistindo")
    try:
        rpc_result = _execute_batch_update(sb, user_id, pack_id, rpc_updates)
    except Exception as e:
        raise AdMetricsImportError(f"Falha ao executar atualização em lote: {e}")

    total_updated = rpc_result.get("total_rows_updated", 0)
    total_changed = rpc_result.get("total_rows_changed", total_updated)
    total_groups_processed = rpc_result.get("total_groups_processed", 0)
    total_ids_sent = rpc_result.get("total_ids_sent", len(final_data))
    ids_not_found_count = rpc_result.get("ids_not_found_count")
    ids_out_of_pack_count = rpc_result.get("ids_out_of_pack_count")
    if ids_not_found_count is not None and ids_out_of_pack_count is not None:
        skipped_no_match = ids_not_found_count + ids_out_of_pack_count
    else:
        skipped_no_match = len(final_data) - total_updated

    logger.info(
        "[AD_METRICS_IMPORT] RPC concluido: %d grupos, %d atualizados (%d com valor novo), %d sem match (not_found=%s, out_of_pack=%s)",
        total_groups_processed, total_updated, total_changed, skipped_no_match, ids_not_found_count, ids_out_of_pack_count,
    )

    # Estatísticas finais
    stats = {
        "processed_rows": processed,
        "unique_ad_date_pairs": len(final_data),
        "leads_aggregated": sum(len(agg['leadscore_values']) for agg in aggregated_data.values()),
        "updated_rows": total_updated,
        "changed_rows": total_changed,
        "skipped_no_match": skipped_no_match,
        "ids_not_found_count": ids_not_found_count,
        "ids_out_of_pack_count": ids_out_of_pack_count,
        "total_update_queries": total_groups_processed,
        "skipped_invalid": skipped_invalid,
        # 140: por vínculo: valores lidos, células puladas e motivo de invalidação
        "custom_columns": custom_report,
    }

    # Sucesso / aviso / planilha vazia. Zero linha aplicada nao e "nada a fazer":
    # e o sintoma mais comum de planilha vinculada ao pack errado.
    stats["spreadsheet_renamed_from"] = renamed_from
    stats["spreadsheet_name"] = cfg.get("spreadsheet_name")

    sheet_date_min = min(unique_dates_set) if unique_dates_set else None
    sheet_date_max = max(unique_dates_set) if unique_dates_set else None
    stats.update(
        _classify_sync_outcome(
            sb, user_id, pack_id,
            total_updated=total_updated,
            unique_pairs=len(final_data),
            sheet_date_min=sheet_date_min,
            sheet_date_max=sheet_date_max,
            ids_not_found_count=ids_not_found_count,
            ids_out_of_pack_count=ids_out_of_pack_count,
        )
    )
    # Renomeacao + sync que nao casou nada e a combinacao que conta a historia do
    # arquivo trocado: junte os dois sinais na mesma frase, nao em dois avisos soltos.
    if renamed_from and stats.get("sync_outcome") == "no_match" and stats.get("outcome_message"):
        stats["outcome_message"] += (
            f" A planilha tambem foi renomeada desde a ultima sincronizacao "
            f"(\"{renamed_from}\" -> \"{cfg.get('spreadsheet_name')}\") — confira se o "
            f"conteudo dela ainda e o mesmo."
        )

    if stats.get("sync_outcome") != "success":
        logger.warning(
            "[AD_METRICS_IMPORT] Sync sem efeito (%s): %s",
            stats.get("outcome_reason"), stats.get("outcome_message"),
        )

    _persist_integration_status(sb, integration_id, user_id, stats)

    logger.info(
        "[AD_METRICS_IMPORT] Concluido: %d processadas, %d atualizadas, %d sem match, %d invalidas",
        processed, total_updated, skipped_no_match, skipped_invalid,
    )
    logger.debug("[AD_METRICS_IMPORT] Stats detalhadas: %s", stats)

    return stats

