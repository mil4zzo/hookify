-- 217: preset de critério de julgamento.
--
-- Um preset é um critério com nome (corte de MQL, CPR alvo por evento, economia do lead),
-- salvo a partir de um pack e usado por packs e pastas. Quem usa fica VINCULADO
-- (`judgment_preset_id`): editar o preset regrava o critério em todos. O valor continua
-- COPIADO no pack (e no `folders.judgment` da pasta): toda leitura de critério segue lendo
-- o pack, nada no caminho de leitura muda. O vínculo só diz de onde a cópia vem e trava
-- os campos que o preset define (como a pasta já trava, 186/187).
--
-- Forma do documento: a mesma de `folders.judgment` (185) — só as chaves que definem valor.
-- Preset é de quem o criou (RLS só do dono). Apagar o preset solta os vínculos (SET NULL):
-- os packs e pastas ficam com os valores, agora próprios.
--
-- Deploy: aplicar ANTES do backend (o backend lê as colunas novas).
BEGIN;

CREATE TABLE IF NOT EXISTS public.judgment_presets (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL DEFAULT auth.uid() REFERENCES auth.users(id) ON DELETE CASCADE,
  name text NOT NULL,
  judgment jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT judgment_presets_name_not_blank CHECK (btrim(name) <> ''),
  CONSTRAINT judgment_presets_name_max_len CHECK (char_length(name) <= 60),
  CONSTRAINT judgment_presets_judgment_is_object CHECK (jsonb_typeof(judgment) = 'object')
);

COMMENT ON TABLE public.judgment_presets IS
  'Critério de julgamento com nome, usado por packs e pastas (judgment_preset_id). Editar regrava em quem usa. Migration 217.';

CREATE UNIQUE INDEX IF NOT EXISTS judgment_presets_user_name
  ON public.judgment_presets (user_id, lower(btrim(name)));

ALTER TABLE public.judgment_presets ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS judgment_presets_own ON public.judgment_presets;
CREATE POLICY judgment_presets_own ON public.judgment_presets
  FOR SELECT TO authenticated
  USING (user_id = (SELECT auth.uid()));

-- Explícito (o lab não tem os default privileges de produção) e sem anon. O usuário só LÊ:
-- gravar passa pelo backend, que valida o documento (D8) e propaga a edição a quem usa.
REVOKE ALL ON TABLE public.judgment_presets FROM anon, authenticated;
GRANT SELECT ON TABLE public.judgment_presets TO authenticated;
GRANT ALL ON TABLE public.judgment_presets TO service_role;

ALTER TABLE public.packs
  ADD COLUMN IF NOT EXISTS judgment_preset_id uuid REFERENCES public.judgment_presets(id) ON DELETE SET NULL;
ALTER TABLE public.folders
  ADD COLUMN IF NOT EXISTS judgment_preset_id uuid REFERENCES public.judgment_presets(id) ON DELETE SET NULL;

COMMENT ON COLUMN public.packs.judgment_preset_id IS
  'Preset de onde vem o critério do pack (217). Os campos que o preset define ficam travados; NULL = critério próprio.';
COMMENT ON COLUMN public.folders.judgment_preset_id IS
  'Preset de onde vem folders.judgment (217). Some sozinho quando a pasta deixa de definir critério.';

-- A propagação acha quem usa o preset por estes índices (só as linhas vinculadas).
CREATE INDEX IF NOT EXISTS packs_judgment_preset_id
  ON public.packs (judgment_preset_id) WHERE judgment_preset_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS folders_judgment_preset_id
  ON public.folders (judgment_preset_id) WHERE judgment_preset_id IS NOT NULL;

-- Pasta que deixa de definir critério (limpa, arrastada para baixo de quem manda, mãe que
-- passou a mandar) não pode continuar "vinculada": a edição do preset voltaria a gravar nela.
-- Gatilho em vez de mexer nas várias funções que zeram `judgment` (185–191).
CREATE OR REPLACE FUNCTION public.folders_preset_follows_judgment()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
  IF NEW.judgment IS NULL THEN
    NEW.judgment_preset_id := NULL;
  END IF;
  RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION public.folders_preset_follows_judgment() FROM PUBLIC;

DROP TRIGGER IF EXISTS folders_preset_follows_judgment ON public.folders;
CREATE TRIGGER folders_preset_follows_judgment
  BEFORE INSERT OR UPDATE OF judgment, judgment_preset_id ON public.folders
  FOR EACH ROW EXECUTE FUNCTION public.folders_preset_follows_judgment();

COMMIT;
