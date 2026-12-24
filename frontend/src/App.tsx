import { useEffect } from 'react';
import { Navigate, Route, Routes, useLocation } from 'react-router';
import { IconSprite } from './components/Icon';
import { Layout } from './components/Layout';
import { ToastProvider } from './components/Toast';
import { AuthProvider, useAuth } from './hooks/useAuth';
import AuditPage from './pages/AuditPage';
import DashboardPage from './pages/DashboardPage';
import LoginPage from './pages/LoginPage';
import PeoplePage from './pages/PeoplePage';
import RegisterPage from './pages/RegisterPage';
import ScannerPage from './pages/ScannerPage';

const TITLES: Record<string, string> = {
  '/': 'Tableau de bord', '/scanner': 'Scanner', '/register': 'Enrôler une personne',
  '/people': 'Personnes', '/audit': "Journal d'audit", '/login': 'Connexion',
};

function Routed() {
  const { state, isAdmin } = useAuth();
  const location = useLocation();

  useEffect(() => {
    const t = TITLES[location.pathname];
    document.title = t ? `${t} — FaceGuard` : "FaceGuard — Contrôle d'accès IA";
  }, [location.pathname]);

  if (state === 'loading') return null;
  if (state === 'out') {
    if (location.pathname === '/login') return <LoginPage />;
    const next = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/login?next=${next}`} replace />;
  }
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/scanner" element={<ScannerPage />} />
        <Route path="/register" element={isAdmin ? <RegisterPage /> : <Navigate to="/" replace />} />
        <Route path="/people" element={<PeoplePage />} />
        <Route path="/audit" element={isAdmin ? <AuditPage /> : <Navigate to="/" replace />} />
        <Route path="/login" element={<Navigate to="/" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Layout>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <ToastProvider>
        <IconSprite />
        <Routed />
      </ToastProvider>
    </AuthProvider>
  );
}
