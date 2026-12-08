-- Volta atrás da 217: os packs e pastas ficam com os valores copiados, sem vínculo.
BEGIN;
DROP TRIGGER IF EXISTS folders_preset_follows_judgment ON public.folders;
DROP FUNCTION IF EXISTS public.folders_preset_follows_judgment();
ALTER TABLE public.folders DROP COLUMN IF EXISTS judgment_preset_id;
ALTER TABLE public.packs DROP COLUMN IF EXISTS judgment_preset_id;
DROP TABLE IF EXISTS public.judgment_presets;
COMMIT;
