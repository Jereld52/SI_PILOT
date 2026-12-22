import { ChevronDown, ChevronRight, Folder, FolderOpen, HardDrive } from "lucide-react";
import { useEffect, useState } from "react";

import { cn } from "@/lib/utils";
import type { FileTreeFolder, FileTreeRoot } from "@/types/api";

interface FolderTreeProps {
  roots: FileTreeRoot[];
  selectedRoot: string;
  selectedFolder: string;
  onSelect: (rootLabel: string, folderPath: string) => void;
}

function formatBytes(value: number): string {
  if (value < 1024) return `${value} o`;
  const units = ["Ko", "Mo", "Go", "To"];
  let amount = value / 1024;
  let index = 0;
  while (amount >= 1024 && index < units.length - 1) {
    amount /= 1024;
    index += 1;
  }
  return `${amount.toLocaleString("fr-FR", { maximumFractionDigits: amount >= 10 ? 0 : 1 })} ${units[index]}`;
}

function formatPercent(value: number): string {
  return `${value.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} %`;
}

function keyOf(rootLabel: string, path: string): string {
  return `${rootLabel}::${path}`;
}

export function FolderTree({
  roots,
  selectedRoot,
  selectedFolder,
  onSelect,
}: FolderTreeProps) {
  const [expanded, setExpanded] = useState<Set<string>>(new Set());

  useEffect(() => {
    setExpanded((current) => {
      const next = new Set(current);
      roots.forEach((root) => next.add(keyOf(root.label, "")));
      return next;
    });
  }, [roots]);

  const toggle = (key: string) =>
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const renderFolder = (
    folder: FileTreeFolder,
    rootLabel: string,
    rootSize: number,
    depth: number,
  ) => {
    const key = keyOf(rootLabel, folder.path);
    const open = expanded.has(key);
    const hasChildren = folder.children.length > 0;
    const selected = selectedRoot === rootLabel && selectedFolder === folder.path;
    const share = rootSize > 0 ? Math.min(100, (folder.size / rootSize) * 100) : 0;
    return (
      <div key={key}>
        <div
          className={cn(
            "flex items-center gap-1 rounded-md pr-2 transition-colors",
            selected ? "bg-primary/15 ring-1 ring-primary/35" : "hover:bg-surface-2/60",
          )}
        >
          {hasChildren ? (
            <button
              type="button"
              aria-label={open ? "Réduire" : "Développer"}
              aria-expanded={open}
              onClick={() => toggle(key)}
              className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded text-muted-2 hover:bg-surface-3 hover:text-foreground"
              style={{ marginLeft: 4 + depth * 16 }}
            >
              {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
            </button>
          ) : (
            <span
              className="inline-flex h-5 w-5 shrink-0"
              style={{ marginLeft: 4 + depth * 16 }}
            />
          )}
          <button
            type="button"
            onClick={() => onSelect(rootLabel, folder.path)}
            className="flex min-w-0 flex-1 items-center gap-2 py-1 text-left"
            title={folder.path}
          >
            {open && hasChildren ? (
              <FolderOpen className="h-3.5 w-3.5 shrink-0 text-accent" />
            ) : (
              <Folder className="h-3.5 w-3.5 shrink-0 text-accent/80" />
            )}
            <span className="min-w-0 flex-1 truncate text-[11px] text-foreground">
              {folder.name}
            </span>
            <span className="hidden shrink-0 text-[10px] text-muted-2 sm:inline">
              {folder.files} fichier(s)
            </span>
            <span className="w-20 shrink-0 text-right text-[11px] font-medium tabular-nums text-foreground">
              {formatBytes(folder.size)}
            </span>
            <span className="w-12 shrink-0 text-right text-[10px] tabular-nums text-accent">
              {formatPercent(folder.percent)}
            </span>
          </button>
        </div>
        <div style={{ paddingLeft: 38 + depth * 16 }} className="pr-2 pb-1">
          <div className="h-1 overflow-hidden rounded-full bg-background/60">
            <div
              className="h-full rounded-full bg-accent/60"
              style={{ width: `${share > 0 ? Math.max(share, 1) : 0}%` }}
            />
          </div>
        </div>
        {open && hasChildren
          ? folder.children.map((child) =>
              renderFolder(child, rootLabel, rootSize, depth + 1),
            )
          : null}
      </div>
    );
  };

  return (
    <div className="space-y-1.5">
      {roots.map((root) => {
        const key = keyOf(root.label, "");
        const open = expanded.has(key);
        const selected = selectedRoot === root.label && !selectedFolder;
        return (
          <div key={key}>
            <div
              className={cn(
                "flex items-center gap-1 rounded-md border border-border-soft bg-background/40 pr-2",
                selected && "border-primary/50 ring-1 ring-primary/25",
              )}
            >
              <button
                type="button"
                aria-label={open ? "Réduire" : "Développer"}
                aria-expanded={open}
                onClick={() => toggle(key)}
                className="ml-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-muted-2 hover:bg-surface-3 hover:text-foreground"
              >
                {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
              </button>
              <button
                type="button"
                onClick={() => onSelect(root.label, "")}
                className="flex min-w-0 flex-1 items-center gap-2 py-1.5 text-left"
                title={root.path}
              >
                <HardDrive className="h-3.5 w-3.5 shrink-0 text-accent" />
                <span className="min-w-0 flex-1 truncate text-xs font-semibold text-foreground">
                  {root.label}
                </span>
                <span className="hidden shrink-0 text-[10px] text-muted-2 sm:inline">
                  {root.files} fichier(s)
                </span>
                <span className="w-20 shrink-0 text-right text-[11px] font-semibold tabular-nums text-foreground">
                  {formatBytes(root.size)}
                </span>
                <span className="w-12 shrink-0 text-right text-[10px] tabular-nums text-accent">
                  {formatPercent(root.percent)}
                </span>
              </button>
            </div>
            <div className="px-2 pb-1">
              <div className="h-1.5 overflow-hidden rounded-full bg-background/60">
                <div
                  className="h-full rounded-full bg-accent"
                  style={{ width: `${root.percent > 0 ? Math.max(root.percent, 1) : 0}%` }}
                />
              </div>
            </div>
            {open
              ? root.children.map((child) => renderFolder(child, root.label, root.size, 0))
              : null}
          </div>
        );
      })}
    </div>
  );
}
