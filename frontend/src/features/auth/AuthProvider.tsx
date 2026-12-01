import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { ApiError, apiFetch } from "@/lib/api";
import type { LoginResponse, MeResponse, User } from "@/types/api";

interface AuthContextValue {
  user: User | null;
  permissions: string[];
  loading: boolean;
  error: string | null;
  login: (email: string, password: string) => Promise<LoginResponse>;
  verifyMfa: (challengeToken: string, code: string) => Promise<LoginResponse>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
  hasPermission: (code: string) => boolean;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [permissions, setPermissions] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadMe = useCallback(async () => {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 15_000);
    try {
      const data = await apiFetch<MeResponse>("/auth/me", {
        signal: controller.signal,
      });
      setUser(data.user);
      setPermissions(data.permissions);
      setError(null);
    } catch (caught) {
      if (caught instanceof DOMException && caught.name === "AbortError") {
        setError(
          "Le service met trop de temps à répondre. Vérifiez que la base de données et l'application sont démarrées, puis réessayez.",
        );
      } else if (caught instanceof ApiError && caught.status === 401) {
        setUser(null);
        setPermissions([]);
      } else {
        setError(caught instanceof Error ? caught.message : "Impossible de vérifier la session.");
      }
    } finally {
      window.clearTimeout(timeout);
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadMe();
    const handleUnauthorized = () => {
      setUser(null);
      setPermissions([]);
    };
    window.addEventListener("auth:unauthorized", handleUnauthorized);
    return () => window.removeEventListener("auth:unauthorized", handleUnauthorized);
  }, [loadMe]);

  const applyLogin = useCallback((data: LoginResponse) => {
    if (data.user) {
      setUser(data.user);
      setPermissions(data.permissions);
    }
    setError(null);
    return data;
  }, []);

  const login = useCallback(
    async (email: string, password: string) => {
      const data = await apiFetch<LoginResponse>("/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      return applyLogin(data);
    },
    [applyLogin],
  );

  const verifyMfa = useCallback(
    async (challengeToken: string, code: string) => {
      const data = await apiFetch<LoginResponse>("/auth/mfa/verify", {
        method: "POST",
        body: JSON.stringify({ challenge_token: challengeToken, code }),
      });
      return applyLogin(data);
    },
    [applyLogin],
  );

  const logout = useCallback(async () => {
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } finally {
      setUser(null);
      setPermissions([]);
    }
  }, []);

  const hasPermission = useCallback(
    (code: string) => permissions.includes(code),
    [permissions],
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      permissions,
      loading,
      error,
      login,
      verifyMfa,
      logout,
      refresh: loadMe,
      hasPermission,
    }),
    [
      user,
      permissions,
      loading,
      error,
      login,
      verifyMfa,
      logout,
      loadMe,
      hasPermission,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth doit être utilisé dans AuthProvider.");
  return context;
}
