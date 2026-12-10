"use client";

import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { AmbientSoundProvider } from "@/components/AmbientSoundBar";
import { api, ApiError, type MeResponse, type SupportResourcesResponse } from "./api";

interface AuthContextValue {
  user: MeResponse | null;
  loading: boolean;
  restricted: boolean;
  refresh: () => Promise<MeResponse | null>;
  logout: () => Promise<void>;
  markRestricted: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

interface SupportContextValue {
  support: SupportResourcesResponse | null;
  loading: boolean;
  refresh: () => Promise<void>;
}

const SupportContext = createContext<SupportContextValue | null>(null);

export interface SimilarReadingMeta {
  impressionId: string;
  fromPostId: string;
}

interface ReadingContextValue {
  rememberImpression: (postId: string, meta: SimilarReadingMeta) => void;
  getImpression: (postId: string) => SimilarReadingMeta | null;
}

const ReadingContext = createContext<ReadingContextValue | null>(null);

export function AppProviders({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<MeResponse | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [restricted, setRestricted] = useState(false);

  const [support, setSupport] = useState<SupportResourcesResponse | null>(null);
  const [supportLoading, setSupportLoading] = useState(true);

  // Strictly in-memory map for Parallel Stories -> Read Post impression feedback (never persisted to storage/URL).
  const impressionsRef = useRef<Map<string, SimilarReadingMeta>>(new Map());

  const refreshAuth = useCallback(async (): Promise<MeResponse | null> => {
    try {
      const me = await api.getMe();
      setUser(me);
      setRestricted(me.status === "suspended" || me.status === "banned");
      return me;
    } catch (err) {
      if (err instanceof ApiError && err.code === "ACCOUNT_RESTRICTED") {
        setRestricted(true);
        return null;
      }
      setUser(null);
      setRestricted(false);
      return null;
    } finally {
      setAuthLoading(false);
    }
  }, []);

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      // Ignore network/401 on logout and clear local auth state regardless.
    } finally {
      setUser(null);
      setRestricted(false);
      impressionsRef.current.clear();
    }
  }, []);

  const markRestricted = useCallback(() => {
    setRestricted(true);
  }, []);

  const refreshSupport = useCallback(async () => {
    try {
      const data = await api.getSupportResources();
      setSupport(data);
    } catch {
      // Keep calm fallback inside SupportBox if endpoint is momentarily unreachable.
    } finally {
      setSupportLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshAuth();
    void refreshSupport();
  }, [refreshAuth, refreshSupport]);

  const rememberImpression = useCallback((postId: string, meta: SimilarReadingMeta) => {
    impressionsRef.current.set(postId, meta);
  }, []);

  const getImpression = useCallback((postId: string): SimilarReadingMeta | null => {
    return impressionsRef.current.get(postId) ?? null;
  }, []);

  const authValue = useMemo(
    () => ({
      user,
      loading: authLoading,
      restricted,
      refresh: refreshAuth,
      logout,
      markRestricted,
    }),
    [user, authLoading, restricted, refreshAuth, logout, markRestricted]
  );

  const supportValue = useMemo(
    () => ({
      support,
      loading: supportLoading,
      refresh: refreshSupport,
    }),
    [support, supportLoading, refreshSupport]
  );

  const readingValue = useMemo(
    () => ({
      rememberImpression,
      getImpression,
    }),
    [rememberImpression, getImpression]
  );

  return (
    <AuthContext.Provider value={authValue}>
      <SupportContext.Provider value={supportValue}>
        <ReadingContext.Provider value={readingValue}>
          <AmbientSoundProvider>{children}</AmbientSoundProvider>
        </ReadingContext.Provider>
      </SupportContext.Provider>
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AppProviders");
  return ctx;
}

export function useSupport(): SupportContextValue {
  const ctx = useContext(SupportContext);
  if (!ctx) throw new Error("useSupport must be used inside AppProviders");
  return ctx;
}

export function useReadingContext(): ReadingContextValue {
  const ctx = useContext(ReadingContext);
  if (!ctx) throw new Error("useReadingContext must be used inside AppProviders");
  return ctx;
}

