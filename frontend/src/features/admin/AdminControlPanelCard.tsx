import { useQuery } from "@tanstack/react-query";
import { Plug, Save, ServerCog } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { useAuth } from "@/features/auth/AuthProvider";
import { ApiError, apiFetch } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { ControlPanelConfig, ControlPanelTestResponse } from "@/types/api";

export function AdminControlPanelCard() {
  const { hasPermission } = useAuth();
  const canRead = hasPermission("admin.settings.read");
  const canManage = hasPermission("admin.settings.manage");

  const [enabled, setEnabled] = useState(false);
  const [url, setUrl] = useState("http://192.168.191.7:8090");
  const [password, setPassword] = useState("");
  const [timeoutSeconds, setTimeoutSeconds] = useState("20");
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<ControlPanelTestResponse | null>(null);
  const [testError, setTestError] = useState<string | null>(null);

  const configQuery = useQuery({
    queryKey: ["admin", "control-panel", "config"],
    queryFn: () => apiFetch<ControlPanelConfig>("/admin/control-panel/config"),
    enabled: canRead,
  });
  const config = configQuery.data;

  useEffect(() => {
    if (!config) return;
    setEnabled(config.enabled);
    setUrl(config.url);
    setPassword("");
    setTimeoutSeconds(String(config.timeout_seconds));
    setTestResult(null);
    setTestError(null);
  }, [config]);

  const saveConfig = async () => {
    setSaving(true);
    try {
      await apiFetch<ControlPanelConfig>("/admin/control-panel/config", {
        method: "PUT",
        body: JSON.stringify({
          enabled,
          url,
          password: password || null,
          timeout_seconds: Number(timeoutSeconds) || 20,
        }),
      });
      toast.success("Configuration du panneau de contrôle enregistrée.");
      setPassword("");
      void configQuery.refetch();
    } catch (error) {
      toast.error(
        error instanceof ApiError ? error.message : "Enregistrement impossible.",
      );
    } finally {
      setSaving(false);
    }
  };

  const testConnection = async () => {
    setTesting(true);
    setTestResult(null);
    setTestError(null);
    try {
      const result = await apiFetch<ControlPanelTestResponse>(
        "/admin/control-panel/test",
        { method: "POST" },
      );
      setTestResult(result);
      toast.success(result.message);
    } catch (error) {
      const message = error instanceof ApiError ? error.message : "Test impossible.";
      setTestError(message);
      toast.error(message);
    } finally {
      setTesting(false);
    }
  };

  return (
    <Card className="panel-sheen border-primary/20">
      <CardHeader>
        <div>
          <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
            Intégration
          </p>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <ServerCog className="h-4 w-4 text-accent" />
            Panneau de contrôle des applications
          </h2>
          <p className="mt-1 text-xs text-muted">
            Connexion au panneau qui démarre, arrête et met à jour les applications du serveur.
            Le mot de passe est chiffré avec la clé de l'application.
          </p>
        </div>
        <Badge tone={config?.configured ? "success" : "neutral"}>
          {config?.configured ? "Configuré" : "Non configuré"}
        </Badge>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <Label htmlFor="control-panel-url">URL du panneau</Label>
            <Input
              id="control-panel-url"
              value={url}
              onChange={(event) => setUrl(event.target.value)}
              placeholder="http://192.168.191.7:8090"
              disabled={!canManage}
            />
            <p className="mt-1 text-[10px] text-muted-2">
              Adresse interne du panneau, sans chemin. Exemple :{" "}
              <span className="font-mono">http://192.168.191.7:8090</span>.
            </p>
          </div>
          <div>
            <Label htmlFor="control-panel-password">
              Mot de passe d'accès
              {config?.password_set ? " (déjà enregistré)" : ""}
            </Label>
            <Input
              id="control-panel-password"
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder={
                config?.password_set ? "Laisser vide pour conserver" : "Mot de passe du panneau"
              }
              disabled={!canManage}
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-4 rounded-lg border border-border-soft bg-background/40 px-3 py-2.5">
          <label className="flex items-center gap-2 text-[11px] text-muted">
            <Switch
              checked={enabled}
              onCheckedChange={setEnabled}
              disabled={!canManage}
            />
            Intégration active
          </label>
          <label className="flex items-center gap-2 text-[11px] text-muted">
            Délai (secondes)
            <Input
              type="number"
              min={5}
              max={300}
              value={timeoutSeconds}
              onChange={(event) => setTimeoutSeconds(event.target.value)}
              disabled={!canManage}
              className="h-8 w-20"
            />
          </label>
        </div>

        <div className="flex flex-wrap gap-2">
          {canManage ? (
            <Button size="sm" loading={saving} onClick={() => void saveConfig()}>
              <Save className="h-3.5 w-3.5" />
              Enregistrer
            </Button>
          ) : null}
          <Button
            variant="secondary"
            size="sm"
            loading={testing}
            onClick={() => void testConnection()}
          >
            <Plug className="h-3.5 w-3.5" />
            Tester la connexion
          </Button>
          {config?.configured ? (
            <Link
              to="/controle-applications"
              className={cn(buttonVariants({ variant: "secondary", size: "sm" }))}
            >
              <ServerCog className="h-3.5 w-3.5" />
              Ouvrir le contrôle
            </Link>
          ) : null}
        </div>

        {testResult ? (
          <div className="rounded-lg border border-success/25 bg-success/10 px-3 py-2 text-[11px] text-success">
            <p className="font-semibold">{testResult.message}</p>
            {testResult.panel_version ? (
              <p className="mt-0.5 text-[10px]">
                Panneau version {testResult.panel_version}
              </p>
            ) : null}
          </div>
        ) : null}
        {testError ? (
          <div className="rounded-lg border border-danger/25 bg-danger/10 px-3 py-2 text-[11px] text-danger">
            <p className="font-semibold">Test de connexion échoué</p>
            <p className="mt-0.5 leading-4">{testError}</p>
          </div>
        ) : null}

        <div className="rounded-lg border border-border-soft bg-background/30 px-3 py-2 text-[10px] leading-4 text-muted-2">
          Le panneau reste accessible directement sur son adresse. SI PILOT relaie les actions
          (démarrer, arrêter, redémarrer, mise à jour) avec le compte configuré et journalise
          chaque opération dans l'audit.
        </div>
      </CardContent>
    </Card>
  );
}
