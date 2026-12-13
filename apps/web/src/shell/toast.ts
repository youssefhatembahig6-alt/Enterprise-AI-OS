import { createContext, useContext } from "react";

export type Toaster = (message: string) => void;
export const ToastContext = createContext<Toaster>(() => undefined);

/** Shows a short confirmation of something that really happened (copied, queued, deleted…). */
export function useToast(): Toaster {
  return useContext(ToastContext);
}
