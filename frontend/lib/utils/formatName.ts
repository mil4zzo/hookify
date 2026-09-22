/**
 * Formata uma string para titlecase (primeira letra de cada palavra maiúscula)
 * @param text Texto a ser formatado
 * @returns Texto formatado em titlecase, ou string vazia se o texto for inválido
 */
export function formatToTitleCase(text: string | null | undefined): string {
  if (!text || typeof text !== 'string') {
    return '';
  }

  // Remove espaços extras e divide em palavras
  const words = text.trim().split(/\s+/);
  
  // Formata cada palavra: primeira letra maiúscula, resto minúscula
  const formattedWords = words.map(word => {
    if (word.length === 0) return '';
    return word.charAt(0).toUpperCase() + word.slice(1).toLowerCase();
  });

  return formattedWords.join(' ');
}


/**
 * Iniciais do usuário para o avatar: nome + último sobrenome ("Victor Milazzo" → VM),
 * ou as duas primeiras letras quando só há um nome. Sem nome no metadata, null — quem
 * chama mostra o ícone genérico.
 *
 * Vive aqui, e não no Topbar, porque o mesmo avatar aparece no rodapé do chat: duas
 * cópias da regra dariam iniciais diferentes para o mesmo usuário no dia em que uma
 * delas mudasse.
 */
export function getUserInitials(user: any): string | null {
  const name = user?.user_metadata?.name || user?.user_metadata?.full_name;
  if (!name || name.trim().length === 0) return null;

  const nameParts = name.trim().split(/\s+/).filter((part: string) => part.length > 0);
  if (nameParts.length >= 2) {
    return (nameParts[0][0] + nameParts[nameParts.length - 1][0]).toUpperCase();
  }
  if (nameParts.length === 1) {
    const firstName = nameParts[0];
    return (firstName.length >= 2 ? firstName.substring(0, 2) : firstName[0]).toUpperCase();
  }
  return null;
}
