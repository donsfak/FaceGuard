import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from 'react';
import { Icon, type IconName } from './Icon';

type Kind = 'info' | 'success' | 'error' | 'warn';
interface ToastItem { id: number; message: string; kind: Kind; leaving: boolean }

const ICONS: Record<Kind, IconName> = { info: 'dots', success: 'check', error: 'alert', warn: 'alert' };
const ToastContext = createContext<(message: string, kind?: Kind) => void>(() => {});

export const useToast = () => useContext(ToastContext);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const nextId = useRef(1);

  const close = useCallback((id: number) => {
    setItems(list => list.map(t => (t.id === id ? { ...t, leaving: true } : t)));
    window.setTimeout(() => setItems(list => list.filter(t => t.id !== id)), 200);
  }, []);

  const toast = useCallback((message: string, kind: Kind = 'info') => {
    const id = nextId.current++;
    setItems(list => [...list.slice(-3), { id, message, kind, leaving: false }]);
    window.setTimeout(() => close(id), 4500);
  }, [close]);

  return (
    <ToastContext.Provider value={toast}>
      {children}
      <div className="toast-stack" aria-live="polite" aria-atomic="false">
        {items.map(t => (
          <div key={t.id} className={`toast ${t.kind} ${t.leaving ? 'leaving' : ''}`} role={t.kind === 'error' ? 'alert' : 'status'}>
            <Icon name={ICONS[t.kind]} />
            <div className="toast-body">{t.message}</div>
            <button className="toast-close" type="button" aria-label="Fermer" onClick={() => close(t.id)}>
              <Icon name="x" />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}
