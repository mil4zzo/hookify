"use client";

import { useState } from "react";
import { IconChevronRight, IconLogout, IconSettings, IconUserFilled } from "@tabler/icons-react";

import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { useAuthManager } from "@/lib/hooks/useAuthManager";
import { useSupabaseAuth } from "@/lib/hooks/useSupabaseAuth";
import { useSettingsModalStore } from "@/lib/store/settingsModal";
import { readAvatarCache } from "@/lib/utils/avatarCache";
import { formatToTitleCase, getUserInitials } from "@/lib/utils/formatName";

/**
 * Conta no rodapé da coluna de conversas, como nos chats de referência.
 *
 * Existe porque o avatar do topbar fica atrás do drawer enquanto o chat está
 * aberto: sem esta linha, sair ou abrir as configurações exige fechar o chat.
 *
 * A foto sai do mesmo cache que o topbar preenche (`readAvatarCache`) — não
 * refaz a busca de conexões do Facebook só para repetir a mesma imagem.
 */
export function ChatAccountRow() {
  const { user } = useSupabaseAuth();
  const { handleLogout } = useAuthManager();
  const openSettings = useSettingsModalStore((s) => s.openSettings);
  const [fotoQuebrou, setFotoQuebrou] = useState(false);

  if (!user) return null;

  const iniciais = getUserInitials(user);
  const foto = readAvatarCache()?.url ?? user.user_metadata?.avatar_url ?? null;
  const nome =
    formatToTitleCase(user.user_metadata?.name || user.user_metadata?.full_name) ||
    user.email?.split("@")[0] ||
    "Usuário";

  return (
    <div className="border-t border-border p-2">
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            className="focus-inset flex h-auto w-full items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-accent"
            aria-label="Conta"
          >
            <span className="relative flex h-7 w-7 flex-shrink-0 items-center justify-center overflow-hidden rounded-full bg-primary">
              {iniciais ? (
                <span className="text-2xs font-semibold text-primary-foreground">{iniciais}</span>
              ) : (
                <IconUserFilled className="h-4 w-4 text-primary-foreground" />
              )}
              {foto && !fotoQuebrou && (
                <img
                  src={foto}
                  alt=""
                  className="absolute inset-0 h-full w-full object-cover"
                  referrerPolicy="no-referrer"
                  onError={() => setFotoQuebrou(true)}
                />
              )}
            </span>
            <span className="min-w-0 flex-1 truncate text-sm text-foreground">{nome}</span>
            <IconChevronRight className="h-4 w-4 flex-shrink-0 text-muted-foreground" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" side="top" className="w-56">
          <div className="px-2 py-1.5">
            <p className="truncate text-sm font-semibold text-foreground">{nome}</p>
            <p className="truncate text-xs text-muted-foreground">{user.email}</p>
          </div>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => openSettings()} className="flex items-center gap-2">
            <IconSettings className="h-4 w-4" />
            Configurações
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => handleLogout()} className="flex items-center gap-2">
            <IconLogout className="h-4 w-4" />
            Sair
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}
