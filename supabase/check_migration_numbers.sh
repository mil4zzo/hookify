#!/bin/sh
# Recusa o commit quando uma migration NOVA reusa um numero que ja existe em
# outro branch (ou em main).
#
# Por que existe: colisao de numero nasce de duas sessoes em paralelo — cada uma
# olha "o ultimo e 146" no seu proprio branch e as duas pegam 147, ambas certas
# no momento em que olharam. Nenhum texto em documentacao evita isso; so uma
# checagem no momento do commit. Aconteceu em 2026-09-09 (a marca de renomeacao
# da planilha e o sandbox do chat pegaram 147/148 ao mesmo tempo).
#
# Convencoes respeitadas:
#   NNN_rollback.sql       acompanha a migration NNN — nao e outra migration
#   NNN_x.template.sql     mesma migration NNN, arquivo auxiliar (145 usa isso)
# Duas migrations sao a MESMA quando o texto entre o numero e o primeiro ponto
# e igual; diferentes => colisao.
#
# --no-renames: um `git mv 147_x 149_x` (a correcao de uma colisao) e R, nao A,
# para o git — sem isto o hook nao veria exatamente o commit que o motivou.
# Limite conhecido: le refs locais e remotos JA BUSCADOS; nao faz fetch no commit.
#
# Rodar a mao:  sh supabase/check_migration_numbers.sh
set -e

novos=$(git -c core.quotePath=false diff --cached --name-only --no-renames --diff-filter=A -- supabase/migrations/ || true)
[ -z "$novos" ] && exit 0

falhou=0
for arquivo in $novos; do
  case "$arquivo" in *.sql) ;; *) continue ;; esac
  base=$(basename "$arquivo")
  num=$(printf '%s' "$base" | sed -n 's/^\([0-9][0-9][0-9]\)_.*/\1/p')
  [ -z "$num" ] && continue
  meu=$(printf '%s' "$base" | sed -n "s/^${num}_\([^.]*\).*/\1/p")
  [ "$meu" = "rollback" ] && continue

  # o proprio commit conta: dois arquivos novos com o mesmo numero sao duas migrations
  for ref in "(este commit)" $(git for-each-ref --format='%(refname:short)' refs/heads refs/remotes); do
    if [ "$ref" = "(este commit)" ]; then
      lista=$(git -c core.quotePath=false diff --cached --name-only --no-renames --diff-filter=A -- supabase/migrations/ || true)
    else
      lista=$(git ls-tree -r --name-only "$ref" -- supabase/migrations/ 2>/dev/null || true)
    fi
    titulos=$(printf '%s\n' "$lista" |
              sed -n "s|.*/\{0,1\}${num}_\([^.]*\).*|\1|p" | grep -v '^rollback$' | sort -u || true)
    for t in $titulos; do
      if [ "$t" != "$meu" ]; then
        echo "ERRO: o numero $num ja e de outra migration."
        echo "      voce esta criando: $base"
        echo "      ja existe em '$ref': ${num}_${t}..."
        falhou=1
      fi
    done
  done
done

if [ "$falhou" -ne 0 ]; then
  proximo=$(
    { git for-each-ref --format='%(refname:short)' refs/heads refs/remotes |
        while read -r r; do git ls-tree -r --name-only "$r" -- supabase/migrations/ 2>/dev/null; done
      git -c core.quotePath=false diff --cached --name-only --no-renames -- supabase/migrations/
    } | sed -n 's|.*/\([0-9][0-9][0-9]\)_.*|\1|p' | sort -u | tail -1
  )
  echo ""
  echo "O proximo numero livre, considerando TODOS os branches, e maior que $proximo."
  echo "Renumere o arquivo, o rollback, o teste e as mencoes ao numero no texto."
  exit 1
fi
exit 0
