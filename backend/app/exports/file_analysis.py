from __future__ import annotations

import io
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib.units import mm
from reportlab.platypus import Spacer

from app.exports.pdf_utils import (
    PdfBranding,
    create_document,
    heading,
    make_table,
    meta_line,
)
from app.schemas.file_analysis import (
    FileAnalysisBucket,
    FileAnalysisOverview,
    FileAnalysisTree,
    FileEntryRead,
    FileTreeFolder,
)

HEADER_FILL = PatternFill("solid", fgColor="772B2F")
HEADER_FONT = Font(color="F3EFE2", bold=True)

EXPORT_FILES_LIMIT = 20000
PDF_TREE_LIMIT = 40
PDF_CREATOR_LIMIT = 30
PDF_EXTENSION_LIMIT = 15
PDF_DUPLICATE_GROUPS = 8
PDF_DUPLICATE_FILES = 10
PDF_HISTORY_LIMIT = 10

SCAN_STATUS_LABELS = {
    "success": "Terminée",
    "running": "En cours",
    "error": "Erreur",
}


@dataclass(frozen=True)
class FileAnalysisExportData:
    overview: FileAnalysisOverview
    tree: FileAnalysisTree
    creators: list[FileAnalysisBucket]
    extensions: list[FileAnalysisBucket]
    unknown_creator_files: int
    unknown_creator_size: int
    files: list[FileEntryRead]
    files_total: int
    filters: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class _TreeRow:
    root: str
    folder: str
    depth: int
    files: int
    size: int
    direct_size: int
    root_percent: float
    total_percent: float


def _format_bytes(value: int | None) -> str:
    if value is None:
        return "—"
    if value < 1024:
        return f"{value} o"
    amount = float(value)
    for unit in ("Ko", "Mo", "Go", "To"):
        amount /= 1024
        if amount < 1024 or unit == "To":
            formatted = f"{amount:.1f}".replace(".", ",")
            return f"{formatted} {unit}"
    return f"{value} o"


def _format_dt(value: datetime | None) -> str:
    if value is None:
        return "—"
    return value.strftime("%d/%m/%Y %H:%M")


def _format_percent(part: int, total: int) -> float:
    return round(part / total * 100, 1) if total else 0.0


def _filters_label(filters: list[tuple[str, str]]) -> str:
    if not filters:
        return "Aucun (toutes les données analysées)"
    return " · ".join(f"{label} : {value}" for label, value in filters)


def _extension_label(key: str) -> str:
    if key in ("", "(sans extension)"):
        return "(sans extension)"
    return key if key.startswith(".") else f".{key}"


def _flatten_tree(tree: FileAnalysisTree) -> list[_TreeRow]:
    rows: list[_TreeRow] = []

    def add_row(
        root_label: str,
        folder_path: str,
        depth: int,
        files: int,
        size: int,
        direct_size: int,
        root_percent: float,
    ) -> None:
        rows.append(
            _TreeRow(
                root=root_label,
                folder=folder_path,
                depth=depth,
                files=files,
                size=size,
                direct_size=direct_size,
                root_percent=root_percent,
                total_percent=_format_percent(size, tree.total_size),
            )
        )

    def walk(folder: FileTreeFolder, root_label: str, depth: int) -> None:
        add_row(
            root_label,
            folder.path,
            depth,
            folder.files,
            folder.size,
            folder.direct_size,
            folder.percent,
        )
        for child in folder.children:
            walk(child, root_label, depth + 1)

    for root in tree.roots:
        children_size = sum(child.size for child in root.children)
        add_row(
            root.label,
            "(racine)",
            0,
            root.files,
            root.size,
            max(0, root.size - children_size),
            100.0 if root.size > 0 else 0.0,
        )
        for child in root.children:
            walk(child, root.label, 1)
    return rows


def _append_sheet(
    workbook: Workbook,
    title: str,
    headers: list[str],
    rows: list[list[Any]],
    *,
    widths: list[int] | None = None,
) -> None:
    sheet = workbook.create_sheet(title[:31])
    sheet.append(headers)
    for cell in sheet[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="center")
    for row in rows:
        sheet.append(row)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for index, header in enumerate(headers, start=1):
        if widths and index <= len(widths) and widths[index - 1]:
            width = widths[index - 1]
        else:
            width = max(14, min(55, len(str(header)) + 6))
            if rows:
                width = max(
                    width,
                    min(
                        55,
                        max(
                            len(str(row[index - 1] if row[index - 1] is not None else ""))
                            for row in rows
                        )
                        + 2,
                    ),
                )
        sheet.column_dimensions[get_column_letter(index)].width = width


def _synthesis_pairs(data: FileAnalysisExportData) -> list[tuple[str, str]]:
    scan = data.overview.latest_scan
    if scan is None:
        return []
    tree_rows = _flatten_tree(data.tree)
    folder_count = sum(1 for row in tree_rows if row.depth > 0)
    analysis_at = scan.finished_at or scan.started_at
    return [
        ("Analyse du", _format_dt(analysis_at)),
        ("Durée de l'analyse", f"{scan.duration_seconds} s" if scan.duration_seconds is not None else "—"),
        ("Filtres appliqués", _filters_label(data.filters)),
        ("Espace analysé", _format_bytes(scan.total_size)),
        ("Fichiers", f"{scan.total_files:,}".replace(",", " ")),
        ("Dossiers (hors racines)", f"{folder_count:,}".replace(",", " ")),
        ("Doublons (groupes)", f"{scan.duplicate_groups:,}".replace(",", " ")),
        ("Espace récupérable (doublons)", _format_bytes(scan.duplicate_waste_size)),
        (
            f"Fichiers inactifs (plus de {data.overview.unused_threshold_months} mois)",
            f"{scan.unused_files:,}".replace(",", " "),
        ),
        ("Espace inactif", _format_bytes(scan.unused_size)),
        ("Auteurs identifiés", str(len(data.creators))),
        ("Documents sans auteur", f"{data.unknown_creator_files:,}".replace(",", " ")),
        (
            "Fichiers dans l'export détaillé",
            f"{len(data.files):,}".replace(",", " ")
            + " / "
            + f"{data.files_total:,}".replace(",", " "),
        ),
    ]


def _bucket_sheet_rows(
    buckets: list[FileAnalysisBucket],
    *,
    total_size: int,
    unknown_files: int = 0,
    unknown_size: int = 0,
    extension_keys: bool = False,
) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for bucket in buckets:
        label = _extension_label(bucket.key) if extension_keys else bucket.key
        rows.append(
            [
                label,
                bucket.files,
                bucket.size,
                _format_bytes(bucket.size),
                _format_percent(bucket.size, total_size),
            ]
        )
    if unknown_files:
        rows.append(
            [
                "Non renseigné (hors documents Office)",
                unknown_files,
                unknown_size,
                _format_bytes(unknown_size),
                _format_percent(unknown_size, total_size),
            ]
        )
    return rows


def file_analysis_xlsx(data: FileAnalysisExportData) -> bytes:
    overview = data.overview
    scan = overview.latest_scan
    workbook = Workbook()
    workbook.remove(workbook.active)
    total_size = scan.total_size if scan else 0

    _append_sheet(
        workbook,
        "Synthèse",
        ["Indicateur", "Valeur"],
        [[label, value] for label, value in _synthesis_pairs(data)],
        widths=[42, 72],
    )

    tree_rows = _flatten_tree(data.tree)
    _append_sheet(
        workbook,
        "Arborescence",
        [
            "Lecteur",
            "Dossier",
            "Niveau",
            "Fichiers",
            "Taille (octets)",
            "Taille directe (octets)",
            "Part du lecteur (%)",
            "Part du total (%)",
        ],
        [
            [
                row.root,
                row.folder,
                row.depth,
                row.files,
                row.size,
                row.direct_size,
                row.root_percent,
                row.total_percent,
            ]
            for row in tree_rows
        ],
        widths=[24, 56, 8, 10, 18, 20, 18, 16],
    )

    _append_sheet(
        workbook,
        "Auteurs",
        ["Créateur", "Fichiers", "Taille (octets)", "Taille", "Part (%)"],
        _bucket_sheet_rows(
            data.creators,
            total_size=total_size,
            unknown_files=data.unknown_creator_files,
            unknown_size=data.unknown_creator_size,
        ),
        widths=[44, 12, 18, 14, 12],
    )

    _append_sheet(
        workbook,
        "Extensions",
        ["Extension", "Fichiers", "Taille (octets)", "Taille", "Part (%)"],
        _bucket_sheet_rows(
            data.extensions,
            total_size=total_size,
            extension_keys=True,
        ),
        widths=[18, 12, 18, 14, 12],
    )

    _append_sheet(
        workbook,
        "Plus gros fichiers",
        [
            "Fichier",
            "Taille (octets)",
            "Taille",
            "Modifié le",
            "Créateur",
            "Lecteur",
            "Dossier",
            "Chemin",
        ],
        [
            [
                entry.name,
                entry.size,
                _format_bytes(entry.size),
                _format_dt(entry.modified_at),
                entry.creator or "",
                entry.root_label,
                entry.folder or "(racine)",
                entry.path,
            ]
            for entry in overview.largest_files
        ],
        widths=[34, 16, 12, 20, 26, 20, 34, 60],
    )

    duplicate_rows: list[list[Any]] = []
    for group in overview.duplicate_groups:
        for index, entry in enumerate(group.files, start=1):
            duplicate_rows.append(
                [
                    group.hash,
                    index,
                    len(group.files),
                    group.size,
                    group.waste,
                    entry.name,
                    entry.size,
                    entry.creator or "",
                    entry.root_label,
                    entry.folder or "(racine)",
                    entry.path,
                ]
            )
    _append_sheet(
        workbook,
        "Doublons",
        [
            "Empreinte SHA-256",
            "Copie",
            "Copies",
            "Taille unitaire (octets)",
            "Récupérable groupe (octets)",
            "Fichier",
            "Taille (octets)",
            "Créateur",
            "Lecteur",
            "Dossier",
            "Chemin",
        ],
        duplicate_rows,
        widths=[42, 8, 8, 18, 22, 34, 14, 24, 20, 32, 56],
    )

    _append_sheet(
        workbook,
        "Fichiers",
        [
            "Fichier",
            "Taille (octets)",
            "Taille",
            "Modifié le",
            "Créé le",
            "Créateur",
            "Lecteur",
            "Dossier",
            "Chemin",
        ],
        [
            [
                entry.name,
                entry.size,
                _format_bytes(entry.size),
                _format_dt(entry.modified_at),
                _format_dt(entry.created_at),
                entry.creator or "",
                entry.root_label,
                entry.folder or "(racine)",
                entry.path,
            ]
            for entry in data.files
        ],
        widths=[34, 16, 12, 20, 20, 26, 20, 34, 60],
    )

    _append_sheet(
        workbook,
        "Historique",
        [
            "Date",
            "Statut",
            "Fichiers",
            "Espace (octets)",
            "Groupes doublons",
            "Espace doublons (octets)",
            "Fichiers inactifs",
            "Durée (s)",
            "Erreur",
        ],
        [
            [
                _format_dt(item.started_at),
                SCAN_STATUS_LABELS.get(item.status, item.status),
                item.total_files,
                item.total_size,
                item.duplicate_groups,
                item.duplicate_waste_size,
                item.unused_files,
                item.duration_seconds if item.duration_seconds is not None else "",
                item.error or "",
            ]
            for item in overview.scans
        ],
        widths=[20, 14, 12, 18, 16, 22, 16, 10, 50],
    )

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _kpi_table(pairs: list[tuple[str, str]]) -> list[list[Any]]:
    rows: list[list[Any]] = [["Indicateur", "Valeur", "Indicateur", "Valeur"]]
    for index in range(0, len(pairs), 2):
        left = pairs[index]
        right = pairs[index + 1] if index + 1 < len(pairs) else ("", "")
        rows.append([left[0], left[1], right[0], right[1]])
    return rows


def _empty_table(text: str) -> object:
    return make_table([[text]], [90 * mm], font_size=8, header=False)


def file_analysis_pdf(
    data: FileAnalysisExportData,
    branding: PdfBranding | None = None,
) -> bytes:
    overview = data.overview
    scan = overview.latest_scan
    if scan is None:
        raise ValueError("Aucune analyse disponible.")
    analysis_at = scan.finished_at or scan.started_at
    filters_summary = (
        f" · {_filters_label(data.filters)}" if data.filters else ""
    )
    buffer = io.BytesIO()
    document = create_document(
        buffer,
        title="Gestion des fichiers — Analyse des partages",
        subtitle=f"Analyse du {_format_dt(analysis_at)}{filters_summary}",
        branding=branding,
    )
    story: list[object] = [meta_line(count=scan.total_files, label="fichier(s) analysé(s)")]

    story.extend(
        [
            heading("Synthèse"),
            make_table(
                _kpi_table(_synthesis_pairs(data)),
                [62 * mm, 78 * mm, 62 * mm, 78 * mm],
                font_size=7,
            ),
            Spacer(1, 8),
        ]
    )

    if data.filters:
        filter_rows: list[list[Any]] = [["Critère", "Valeur"]] + [
            [label, value] for label, value in data.filters
        ]
        story.extend(
            [
                heading("Filtres appliqués"),
                make_table(filter_rows, [45 * mm, 235 * mm], font_size=7),
                Spacer(1, 8),
            ]
        )

    if data.tree.roots:
        root_rows: list[list[Any]] = [
            ["Lecteur", "Chemin", "Fichiers", "Taille", "Part (%)"]
        ] + [
            [
                root.label,
                root.path,
                root.files,
                _format_bytes(root.size),
                root.percent,
            ]
            for root in data.tree.roots
        ]
        story.extend(
            [
                heading("Lecteurs analysés"),
                make_table(root_rows, [35 * mm, 145 * mm, 25 * mm, 35 * mm, 30 * mm], font_size=7),
                Spacer(1, 8),
            ]
        )

    tree_rows = sorted(
        _flatten_tree(data.tree), key=lambda row: (-row.size, row.root.lower(), row.folder.lower())
    )
    top_tree = tree_rows[:PDF_TREE_LIMIT]
    if top_tree:
        rows: list[list[Any]] = [
            ["Lecteur", "Dossier", "Fichiers", "Taille", "Part du lecteur (%)"]
        ] + [
            [
                row.root,
                row.folder,
                row.files,
                _format_bytes(row.size),
                row.root_percent,
            ]
            for row in top_tree
        ]
        story.extend(
            [
                heading(f"Dossiers les plus volumineux (top {PDF_TREE_LIMIT})"),
                make_table(rows, [32 * mm, 145 * mm, 22 * mm, 32 * mm, 38 * mm], font_size=7),
                Spacer(1, 8),
            ]
        )

    scan_total_size = scan.total_size
    creator_rows: list[list[Any]] = [
        ["Créateur", "Fichiers", "Taille", "Part (%)"]
    ]
    for bucket in data.creators[:PDF_CREATOR_LIMIT]:
        creator_rows.append(
            [
                bucket.key,
                bucket.files,
                _format_bytes(bucket.size),
                _format_percent(bucket.size, scan_total_size),
            ]
        )
    if data.unknown_creator_files:
        creator_rows.append(
            [
                "Non renseigné (hors documents Office)",
                data.unknown_creator_files,
                _format_bytes(data.unknown_creator_size),
                _format_percent(data.unknown_creator_size, scan_total_size),
            ]
        )
    story.extend(
        [
            heading(f"Auteurs des documents (top {PDF_CREATOR_LIMIT})"),
            make_table(creator_rows, [125 * mm, 25 * mm, 40 * mm, 35 * mm], font_size=7)
            if len(creator_rows) > 1
            else _empty_table("Aucun auteur identifié."),
            Spacer(1, 8),
        ]
    )

    extension_rows: list[list[Any]] = [
        ["Extension", "Fichiers", "Taille", "Part (%)"]
    ] + [
        [
            _extension_label(bucket.key),
            bucket.files,
            _format_bytes(bucket.size),
            _format_percent(bucket.size, scan_total_size),
        ]
        for bucket in data.extensions[:PDF_EXTENSION_LIMIT]
    ]
    story.extend(
        [
            heading("Répartition par extension"),
            make_table(extension_rows, [125 * mm, 25 * mm, 40 * mm, 35 * mm], font_size=7)
            if len(extension_rows) > 1
            else _empty_table("Aucune extension."),
            Spacer(1, 8),
        ]
    )

    largest_rows: list[list[Any]] = [
        ["Fichier", "Taille", "Modifié le", "Créateur", "Dossier"]
    ] + [
        [
            entry.name,
            _format_bytes(entry.size),
            _format_dt(entry.modified_at),
            entry.creator or "—",
            f"{entry.root_label} / {entry.folder or '(racine)'}",
        ]
        for entry in overview.largest_files
    ]
    story.extend(
        [
            heading("Plus gros fichiers"),
            make_table(largest_rows, [65 * mm, 24 * mm, 30 * mm, 42 * mm, 90 * mm], font_size=7)
            if len(largest_rows) > 1
            else _empty_table("Aucun fichier."),
            Spacer(1, 8),
        ]
    )

    duplicate_rows: list[list[Any]] = [
        ["Empreinte", "Copie", "Taille", "Récupérable", "Chemin"]
    ]
    for group in overview.duplicate_groups[:PDF_DUPLICATE_GROUPS]:
        for index, entry in enumerate(group.files[:PDF_DUPLICATE_FILES], start=1):
            duplicate_rows.append(
                [
                    group.hash[:16],
                    f"{index}/{len(group.files)}",
                    _format_bytes(group.size),
                    _format_bytes(group.waste),
                    entry.path,
                ]
            )
    story.extend(
        [
            heading("Doublons (par empreinte SHA-256)"),
            make_table(duplicate_rows, [28 * mm, 16 * mm, 22 * mm, 28 * mm, 170 * mm], font_size=6.5)
            if len(duplicate_rows) > 1
            else _empty_table("Aucun doublon détecté."),
            Spacer(1, 8),
        ]
    )

    history_rows: list[list[Any]] = [
        ["Date", "Statut", "Fichiers", "Espace", "Doublons", "Durée (s)"]
    ] + [
        [
            _format_dt(item.started_at),
            SCAN_STATUS_LABELS.get(item.status, item.status),
            item.total_files,
            _format_bytes(item.total_size),
            _format_bytes(item.duplicate_waste_size)
            if item.duplicate_groups
            else "—",
            item.duration_seconds if item.duration_seconds is not None else "—",
        ]
        for item in overview.scans[:PDF_HISTORY_LIMIT]
    ]
    story.extend(
        [
            heading("Historique des analyses"),
            make_table(history_rows, [38 * mm, 25 * mm, 22 * mm, 32 * mm, 32 * mm, 22 * mm], font_size=7)
            if len(history_rows) > 1
            else _empty_table("Aucune analyse."),
        ]
    )

    document.build(story)
    return buffer.getvalue()
