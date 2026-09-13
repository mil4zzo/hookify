/**
 * O avaliador de CRITÉRIO da tela, chamado de fora — só para o diferencial do chat
 * (supabase/tests/150_criterio_diferencial.py).
 *
 * Por que existe: o chat traduz o critério de validação do usuário para SQL
 * (backend/app/services/chat/criteria.py). A única prova de que a tradução diz o
 * mesmo que a tela é rodar o avaliador DA TELA sobre as mesmas linhas e comparar quem
 * passa — não uma segunda cópia da regra.
 *
 *   npx tsx scripts/criteria-eval.ts entrada.json saida.json
 *
 * entrada: { rows: linhas da RPC do Manager (group_by=ad_name), criteria: [{name, tree}],
 *            context: { actionType, mqlLeadscoreMin } }
 * saída:   { result: { [name]: group_key[] }, registry: [{ id, kind, ratio }] }
 */
import { readFileSync, writeFileSync } from "node:fs";

import { rowMatchesRules, type RuleEvaluationContext, type RuleRow } from "@/lib/rules/evaluate";
import { RULE_FIELDS } from "@/lib/rules/fields";
import { normalizeRuleTree } from "@/lib/rules/types";

interface Entrada {
  rows: RuleRow[];
  criteria: { name: string; tree: unknown }[];
  context: RuleEvaluationContext;
}

const [inPath, outPath] = process.argv.slice(2);
if (!inPath || !outPath) {
  console.error("uso: npx tsx scripts/criteria-eval.ts entrada.json saida.json");
  process.exit(2);
}

const entrada = JSON.parse(readFileSync(inPath, "utf-8")) as Entrada;
const result: Record<string, string[]> = {};
for (const criterion of entrada.criteria) {
  const rules = normalizeRuleTree(criterion.tree);
  result[criterion.name] = entrada.rows
    .filter((row) => rowMatchesRules(row, rules, entrada.context))
    .map((row) => String(row.group_key ?? row.ad_name));
}
const registry = RULE_FIELDS.map((f) => ({ id: f.id, kind: f.kind, ratio: Boolean(f.isRatioPercent) }));
writeFileSync(outPath, JSON.stringify({ result, registry }));
