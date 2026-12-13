/** True when the text contains Arabic script (used to set dir="rtl" on that text only). */
export const isArabic = (s: string) => /[؀-ۿ]/.test(s);
