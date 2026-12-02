import { useQuery } from "@tanstack/react-query";
import { Save, X } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { ApiError, apiFetch } from "@/lib/api";
import type { LdapDirectoryGroupList, LdapProfile, LdapProfileList } from "@/types/api";

interface LdapProfilesDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function LdapProfilesDialog({ open, onOpenChange }: LdapProfilesDialogProps) {
  const [drafts, setDrafts] = useState<LdapProfile[]>([]);
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);

  const profilesQuery = useQuery({
    queryKey: ["ldap", "profiles"],
    queryFn: () => apiFetch<LdapProfileList>("/ldap/profiles"),
    enabled: open,
    staleTime: 30_000,
  });
  const groupsQuery = useQuery({
    queryKey: ["ldap", "directory", "groups", "all"],
    queryFn: () => apiFetch<LdapDirectoryGroupList>("/ldap/directory/groups?limit=1000"),
    enabled: open,
    staleTime: 60_000,
  });

  useEffect(() => {
    if (!open || !profilesQuery.data) return;
    setDrafts(profilesQuery.data.profiles.map((profile) => ({ ...profile })));
    setChoices({});
  }, [open, profilesQuery.data]);

  const groups = groupsQuery.data?.rows ?? [];

  const update = (key: string, patch: Partial<LdapProfile>) =>
    setDrafts((current) =>
      current.map((profile) => (profile.key === key ? { ...profile, ...patch } : profile)),
    );

  const removeGroup = (key: string, dn: string) =>
    setDrafts((current) =>
      current.map((profile) =>
        profile.key === key
          ? { ...profile, group_dns: profile.group_dns.filter((item) => item !== dn) }
          : profile,
      ),
    );

  const addGroup = (key: string) => {
    const dn = choices[key];
    if (!dn) return;
    setDrafts((current) =>
      current.map((profile) =>
        profile.key === key && !profile.group_dns.includes(dn)
          ? { ...profile, group_dns: [...profile.group_dns, dn] }
          : profile,
      ),
    );
    setChoices((current) => ({ ...current, [key]: "" }));
  };

  const groupName = (dn: string) =>
    groups.find((group) => group.distinguished_name === dn)?.name ??
    dn.split(",")[0]?.replace(/^CN=/i, "") ??
    dn;

  const save = async () => {
    setSaving(true);
    try {
      const result = await apiFetch<LdapProfileList>("/ldap/profiles", {
        method: "PUT",
        body: JSON.stringify({
          profiles: drafts.map((profile) => ({
            key: profile.key,
            label: profile.label.trim() || profile.key,
            ou_dn: profile.ou_dn.trim(),
            group_dns: profile.group_dns,
            valid_days: Math.max(0, Number(profile.valid_days) || 0),
            description: profile.description.trim(),
          })),
        }),
      });
      setDrafts(result.profiles.map((profile) => ({ ...profile })));
      toast.success("Profils de création enregistrés.");
      onOpenChange(false);
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Enregistrement impossible.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] max-w-4xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Profils de création de comptes</DialogTitle>
          <DialogDescription>
            Définissez pour chaque profil l'OU cible, les groupes par défaut, la durée de validité
            et la description. Ces valeurs préremplissent le formulaire de création.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          {profilesQuery.isLoading ? (
            <p className="text-xs text-muted-2">Chargement…</p>
          ) : null}
          {drafts.map((profile) => (
            <section
              key={profile.key}
              className="rounded-xl border border-border-soft bg-background/40 p-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs font-semibold text-foreground">{profile.label}</p>
                <span className="font-mono text-[9px] uppercase tracking-wide text-muted-2">
                  {profile.key}
                </span>
              </div>
              <div className="mt-3 grid gap-3 sm:grid-cols-2">
                <div>
                  <Label htmlFor={`profile-label-${profile.key}`}>Libellé</Label>
                  <Input
                    id={`profile-label-${profile.key}`}
                    value={profile.label}
                    onChange={(event) => update(profile.key, { label: event.target.value })}
                  />
                </div>
                <div>
                  <Label htmlFor={`profile-validity-${profile.key}`}>
                    Validité (jours, 0 = sans expiration)
                  </Label>
                  <Input
                    id={`profile-validity-${profile.key}`}
                    type="number"
                    min={0}
                    max={3650}
                    value={profile.valid_days}
                    onChange={(event) =>
                      update(profile.key, { valid_days: Number(event.target.value) })
                    }
                  />
                </div>
              </div>
              <div className="mt-3">
                <Label htmlFor={`profile-ou-${profile.key}`}>OU cible</Label>
                <Input
                  id={`profile-ou-${profile.key}`}
                  value={profile.ou_dn}
                  onChange={(event) => update(profile.key, { ou_dn: event.target.value })}
                  placeholder="Vide = OU de création configurée dans la connexion"
                  className="font-mono text-[11px]"
                />
              </div>
              <div className="mt-3">
                <Label htmlFor={`profile-description-${profile.key}`}>Description du compte</Label>
                <Input
                  id={`profile-description-${profile.key}`}
                  value={profile.description}
                  onChange={(event) => update(profile.key, { description: event.target.value })}
                />
              </div>
              <div className="mt-3">
                <Label>Groupes par défaut</Label>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {profile.group_dns.length === 0 ? (
                    <p className="text-[10px] text-muted-2">Aucun groupe.</p>
                  ) : (
                    profile.group_dns.map((dn) => (
                      <span
                        key={dn}
                        className="inline-flex items-center gap-1 rounded-md border border-border-soft bg-background/60 px-2 py-1 text-[10px] text-foreground"
                      >
                        {groupName(dn)}
                        <button
                          type="button"
                          aria-label={`Retirer ${groupName(dn)}`}
                          className="text-muted-2 transition-colors hover:text-danger"
                          onClick={() => removeGroup(profile.key, dn)}
                        >
                          <X className="h-3 w-3" />
                        </button>
                      </span>
                    ))
                  )}
                </div>
                <div className="mt-2 flex gap-2">
                  <Select
                    value={choices[profile.key] ?? ""}
                    onChange={(event) =>
                      setChoices((current) => ({
                        ...current,
                        [profile.key]: event.target.value,
                      }))
                    }
                    aria-label={`Ajouter un groupe à ${profile.label}`}
                  >
                    <option value="">Ajouter un groupe…</option>
                    {groups
                      .filter((group) => !profile.group_dns.includes(group.distinguished_name))
                      .map((group) => (
                        <option key={group.distinguished_name} value={group.distinguished_name}>
                          {group.name}
                        </option>
                      ))}
                  </Select>
                  <Button
                    variant="secondary"
                    size="sm"
                    type="button"
                    disabled={!choices[profile.key]}
                    onClick={() => addGroup(profile.key)}
                  >
                    Ajouter
                  </Button>
                </div>
              </div>
            </section>
          ))}

          <div className="flex justify-end gap-2 border-t border-border-soft pt-3">
            <Button variant="ghost" onClick={() => onOpenChange(false)}>
              Annuler
            </Button>
            <Button loading={saving} onClick={() => void save()}>
              <Save className="h-3.5 w-3.5" />
              Enregistrer les profils
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
