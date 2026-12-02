import { useQuery } from "@tanstack/react-query";
import { Save, Wand2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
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
import { Switch } from "@/components/ui/switch";
import { ApiError, apiFetch } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  LdapDirectoryActionResponse,
  LdapDirectoryGroupList,
  LdapDirectoryUser,
  LdapProfile,
  LdapProfileList,
} from "@/types/api";

interface LdapUserDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  user: LdapDirectoryUser | null;
  onSaved: () => void;
  upnSuffix?: string;
}

interface Draft {
  login: string;
  firstName: string;
  lastName: string;
  email: string;
  department: string;
  title: string;
  phone: string;
  password: string;
  enabled: boolean;
  profile: string;
  ouDn: string;
  groupDns: string[];
  expiresAt: string;
  description: string;
}

const EMPTY: Draft = {
  login: "",
  firstName: "",
  lastName: "",
  email: "",
  department: "",
  title: "",
  phone: "",
  password: "",
  enabled: true,
  profile: "",
  ouDn: "",
  groupDns: [],
  expiresAt: "",
  description: "",
};

function isoDatePlusDays(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() + days);
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

function suggestLogin(firstName: string, lastName: string): string {
  return `${firstName}.${lastName}`
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9.-]/g, "")
    .replace(/\.+/g, ".")
    .replace(/^\.|\.$/g, "")
    .slice(0, 20);
}

export function LdapUserDialog({ open, onOpenChange, user, onSaved, upnSuffix }: LdapUserDialogProps) {
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [saving, setSaving] = useState(false);
  const [groupToAdd, setGroupToAdd] = useState("");
  const appliedDefault = useRef(false);

  const profilesQuery = useQuery({
    queryKey: ["ldap", "profiles"],
    queryFn: () => apiFetch<LdapProfileList>("/ldap/profiles"),
    enabled: open && !user,
    staleTime: 60_000,
  });
  const groupsQuery = useQuery({
    queryKey: ["ldap", "directory", "groups", "all"],
    queryFn: () => apiFetch<LdapDirectoryGroupList>("/ldap/directory/groups?limit=1000"),
    enabled: open,
    staleTime: 60_000,
  });

  const profiles = profilesQuery.data?.profiles ?? [];
  const groups = groupsQuery.data?.rows ?? [];
  const selectedProfile = profiles.find((profile) => profile.key === draft.profile);

  const applyProfile = (key: string, source: LdapProfile[] = profiles) => {
    const profile = source.find((item) => item.key === key);
    setDraft((current) => ({
      ...current,
      profile: key,
      ouDn: profile?.ou_dn ?? "",
      groupDns: profile?.group_dns ?? [],
      description: profile?.description ?? "",
      expiresAt:
        profile && profile.valid_days > 0 ? isoDatePlusDays(profile.valid_days) : "",
    }));
  };

  useEffect(() => {
    if (!open) {
      appliedDefault.current = false;
      return;
    }
    if (user || appliedDefault.current) return;
    const list = profilesQuery.data?.profiles;
    if (!list?.length) return;
    appliedDefault.current = true;
    applyProfile(list[0].key, list);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, user, profilesQuery.data]);

  useEffect(() => {
    if (!open) return;
    setGroupToAdd("");
    setDraft(
      user
        ? {
            login: user.login,
            firstName: user.first_name ?? "",
            lastName: user.last_name ?? "",
            email: user.email ?? "",
            department: user.department ?? "",
            title: user.title ?? "",
            phone: user.phone ?? "",
            password: "",
            enabled: user.enabled,
            profile: "",
            ouDn: "",
            groupDns: [],
            expiresAt: "",
            description: "",
          }
        : EMPTY,
    );
  }, [open, user]);

  const update = (field: keyof Draft, value: string | boolean) =>
    setDraft((current) => ({ ...current, [field]: value }));

  const generateLogin = () => {
    const login = suggestLogin(draft.firstName, draft.lastName);
    if (!login) {
      toast.error("Renseignez d'abord le prénom et le nom.");
      return;
    }
    setDraft((current) => ({
      ...current,
      login,
      email:
        current.email || !upnSuffix || upnSuffix === "@"
          ? current.email
          : `${login}${upnSuffix}`,
    }));
  };

  const groupName = (dn: string) =>
    groups.find((group) => group.distinguished_name === dn)?.name ??
    dn.split(",")[0]?.replace(/^CN=/i, "") ??
    dn;

  const removeGroup = (dn: string) =>
    setDraft((current) => ({
      ...current,
      groupDns: current.groupDns.filter((item) => item !== dn),
    }));

  const addGroup = () => {
    if (!groupToAdd) return;
    setDraft((current) =>
      current.groupDns.includes(groupToAdd)
        ? current
        : { ...current, groupDns: [...current.groupDns, groupToAdd] },
    );
    setGroupToAdd("");
  };

  const save = async () => {
    if (!draft.firstName.trim() || !draft.lastName.trim() || !draft.email.trim()) {
      toast.error("Le prénom, le nom et l'adresse e-mail sont obligatoires.");
      return;
    }
    if (!user && !/^[a-zA-Z0-9._-]{1,20}$/.test(draft.login.trim())) {
      toast.error("L'identifiant doit contenir 1 à 20 caractères : lettres, chiffres, point, tiret ou underscore.");
      return;
    }
    if (!user && draft.expiresAt && draft.expiresAt < isoDatePlusDays(0)) {
      toast.error("La date de fin de validité est déjà passée.");
      return;
    }
    setSaving(true);
    try {
      const result = await apiFetch<LdapDirectoryActionResponse>("/ldap/directory/users", {
        method: user ? "PATCH" : "POST",
        body: JSON.stringify(
          user
            ? {
                user_dn: user.distinguished_name,
                first_name: draft.firstName.trim(),
                last_name: draft.lastName.trim(),
                email: draft.email.trim(),
                department: draft.department.trim() || "",
                title: draft.title.trim() || "",
                phone: draft.phone.trim() || "",
                enabled: draft.enabled,
                password: draft.password.trim() || null,
              }
            : {
                login: draft.login.trim(),
                first_name: draft.firstName.trim(),
                last_name: draft.lastName.trim(),
                email: draft.email.trim(),
                department: draft.department.trim() || null,
                title: draft.title.trim() || null,
                phone: draft.phone.trim() || null,
                password: draft.password.trim() || null,
                profile: draft.profile || null,
                ou_dn: draft.ouDn.trim() || null,
                group_dns: draft.groupDns,
                expires_at: draft.expiresAt || null,
                description: draft.description.trim() || null,
              },
        ),
      });
      toast.success(result.message);
      onSaved();
      onOpenChange(false);
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Enregistrement impossible.");
    } finally {
      setSaving(false);
    }
  };

  const availableGroups = groups.filter(
    (group) => !draft.groupDns.includes(group.distinguished_name),
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] max-w-3xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>
            {user ? `Modifier ${user.display_name || user.login}` : "Créer un utilisateur Active Directory"}
          </DialogTitle>
          <DialogDescription>
            {user
              ? "Les modifications sont appliquées directement dans l'annuaire."
              : "Choisissez un profil : l'OU, les groupes, la description et la durée de validité sont préremplis."}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          {!user ? (
            <section className="space-y-2">
              <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-accent">
                Profil de compte
              </p>
              {profilesQuery.isLoading ? (
                <p className="text-[10px] text-muted-2">Chargement des profils…</p>
              ) : (
                <div className="grid gap-2 sm:grid-cols-3">
                  {profiles.map((profile) => (
                    <button
                      key={profile.key}
                      type="button"
                      onClick={() => applyProfile(profile.key)}
                      className={cn(
                        "rounded-lg border px-3 py-2 text-left transition-colors",
                        draft.profile === profile.key
                          ? "border-primary/55 bg-primary/10"
                          : "border-border-soft bg-background/40 hover:border-primary/30",
                      )}
                    >
                      <p className="text-xs font-medium text-foreground">{profile.label}</p>
                      <p className="mt-0.5 text-[10px] text-muted-2">
                        {profile.valid_days > 0
                          ? `${profile.valid_days} jours`
                          : "Sans expiration"}{" "}
                        · {profile.group_dns.length} groupe(s)
                      </p>
                    </button>
                  ))}
                </div>
              )}
              {selectedProfile?.ou_dn ? (
                <p className="text-[10px] text-muted-2">
                  OU cible : <span className="font-mono">{selectedProfile.ou_dn}</span>
                </p>
              ) : null}
            </section>
          ) : null}

          <section className="space-y-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-accent">
              Identité
            </p>
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <Label htmlFor="ad-first">Prénom *</Label>
                <Input
                  id="ad-first"
                  value={draft.firstName}
                  onChange={(event) => update("firstName", event.target.value)}
                />
              </div>
              <div>
                <Label htmlFor="ad-last">Nom *</Label>
                <Input
                  id="ad-last"
                  value={draft.lastName}
                  onChange={(event) => update("lastName", event.target.value)}
                />
              </div>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <Label htmlFor="ad-login">Identifiant (sAMAccountName) *</Label>
                <div className="flex gap-2">
                  <Input
                    id="ad-login"
                    value={draft.login}
                    onChange={(event) => update("login", event.target.value)}
                    disabled={Boolean(user)}
                    placeholder="prenom.nom"
                    maxLength={20}
                  />
                  {!user ? (
                    <Button variant="secondary" size="sm" type="button" onClick={generateLogin}>
                      <Wand2 className="h-3.5 w-3.5" />
                      Générer
                    </Button>
                  ) : null}
                </div>
              </div>
              <div>
                <Label htmlFor="ad-email">Adresse e-mail *</Label>
                <Input
                  id="ad-email"
                  type="email"
                  value={draft.email}
                  onChange={(event) => update("email", event.target.value)}
                  placeholder={upnSuffix ? `prenom.nom${upnSuffix}` : "prenom.nom@exemple.fr"}
                />
              </div>
            </div>
          </section>

          <section className="space-y-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-accent">
              Organisation
            </p>
            <div className="grid gap-3 sm:grid-cols-3">
              <div>
                <Label htmlFor="ad-department">Service / département</Label>
                <Input
                  id="ad-department"
                  value={draft.department}
                  onChange={(event) => update("department", event.target.value)}
                />
              </div>
              <div>
                <Label htmlFor="ad-title">Fonction</Label>
                <Input
                  id="ad-title"
                  value={draft.title}
                  onChange={(event) => update("title", event.target.value)}
                />
              </div>
              <div>
                <Label htmlFor="ad-phone">Téléphone</Label>
                <Input
                  id="ad-phone"
                  value={draft.phone}
                  onChange={(event) => update("phone", event.target.value)}
                />
              </div>
            </div>
          </section>

          {!user ? (
            <>
              <section className="space-y-3">
                <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-accent">
                  Compte
                </p>
                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <Label htmlFor="ad-ou">OU de création</Label>
                    <Input
                      id="ad-ou"
                      value={draft.ouDn}
                      onChange={(event) => update("ouDn", event.target.value)}
                      placeholder="OU par défaut de l'annuaire"
                      className="font-mono text-[11px]"
                    />
                  </div>
                  <div>
                    <Label htmlFor="ad-expires">Fin de validité</Label>
                    <Input
                      id="ad-expires"
                      type="date"
                      value={draft.expiresAt}
                      onChange={(event) => update("expiresAt", event.target.value)}
                    />
                    <p className="mt-1 text-[10px] text-muted-2">
                      Vide = aucune expiration. Préremplie depuis le profil.
                    </p>
                  </div>
                </div>
                <div>
                  <Label htmlFor="ad-description">Description du compte</Label>
                  <Input
                    id="ad-description"
                    value={draft.description}
                    onChange={(event) => update("description", event.target.value)}
                    placeholder="Ex. : compte temporaire — remplacement"
                  />
                </div>
              </section>

              <section className="space-y-2">
                <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-accent">
                  Groupes
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {draft.groupDns.length === 0 ? (
                    <p className="text-[10px] text-muted-2">Aucun groupe sélectionné.</p>
                  ) : (
                    draft.groupDns.map((dn) => (
                      <span
                        key={dn}
                        className="inline-flex items-center gap-1 rounded-md border border-border-soft bg-background/50 px-2 py-1 text-[10px] text-foreground"
                      >
                        {groupName(dn)}
                        <button
                          type="button"
                          aria-label={`Retirer ${groupName(dn)}`}
                          className="text-muted-2 transition-colors hover:text-danger"
                          onClick={() => removeGroup(dn)}
                        >
                          <X className="h-3 w-3" />
                        </button>
                      </span>
                    ))
                  )}
                </div>
                <div className="flex gap-2">
                  <Select
                    value={groupToAdd}
                    onChange={(event) => setGroupToAdd(event.target.value)}
                    aria-label="Ajouter un groupe"
                  >
                    <option value="">Ajouter un groupe…</option>
                    {availableGroups.map((group) => (
                      <option key={group.distinguished_name} value={group.distinguished_name}>
                        {group.name}
                      </option>
                    ))}
                  </Select>
                  <Button
                    variant="secondary"
                    size="sm"
                    type="button"
                    disabled={!groupToAdd}
                    onClick={addGroup}
                  >
                    Ajouter
                  </Button>
                </div>
              </section>
            </>
          ) : null}

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <Label htmlFor="ad-password">
                {user ? "Nouveau mot de passe (optionnel)" : "Mot de passe (optionnel)"}
              </Label>
              <Input
                id="ad-password"
                type="password"
                autoComplete="new-password"
                value={draft.password}
                onChange={(event) => update("password", event.target.value)}
                placeholder={user ? "Laisser vide pour conserver" : "Nécessite LDAPS"}
              />
            </div>
            {user ? (
              <div className="flex items-center gap-2 self-end rounded-lg border border-border-soft px-3 py-2">
                <Switch checked={draft.enabled} onCheckedChange={(value) => update("enabled", value)} />
                <span className="text-[11px] text-muted">Compte activé dans Active Directory</span>
              </div>
            ) : null}
          </div>

          <div className="rounded-lg border border-warning/20 bg-warning/[0.04] px-3 py-2 text-[10px] leading-4 text-warning">
            La définition ou la réinitialisation d'un mot de passe nécessite une connexion LDAPS.
            Sans mot de passe, le compte est créé désactivé.
          </div>

          <div className="flex justify-end gap-2 border-t border-border-soft pt-3">
            <Button variant="ghost" onClick={() => onOpenChange(false)}>
              Annuler
            </Button>
            <Button loading={saving} onClick={() => void save()}>
              <Save className="h-3.5 w-3.5" />
              {user ? "Enregistrer" : "Créer l'utilisateur"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
