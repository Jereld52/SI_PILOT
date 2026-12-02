from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.errors import PermissionDeniedError, ValidationAppError
from app.core.permissions import has_permission
from app.models.ai import AiRun
from app.models.assets import Asset, AssetCategory, AssetSoftware
from app.models.auth import User
from app.models.communication import Communication, Meeting, MeetingPoint, Training
from app.models.contracts import Contract
from app.models.network import NetworkShare
from app.models.organization import Agent
from app.models.setting import Setting
from app.models.tickets import Ticket, TicketAsset, TicketComment, TicketStatus
from app.schemas.ai import (
    AiActionProposal,
    AiChatMessage,
    AiChatResponse,
    AiComposeRequest,
    AiComposeResponse,
    AiConfigRead,
    AiConfigUpdate,
    AiContext,
    AiModelsResponse,
    AiRunRead,
    AiSource,
    AiStatusRead,
    AiTestResponse,
)
from app.services import ai_tools_service
from app.services.audit_service import write_audit
from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "azure_openai": "https://<ressource>.openai.azure.com/openai/deployments/<deploiement>",
    "mistral": "https://api.mistral.ai/v1",
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "anthropic": "https://api.anthropic.com/v1",
    "albert": "https://albert.api.etalab.gouv.fr/v1",
    "ollama": "http://127.0.0.1:11434/v1",
    "openwebui": "https://ai.example.org/api",
    "custom": "",
}

DEFAULT_MODELS = {
    "openai": "gpt-4.1-mini",
    "azure_openai": "<nom-du-deploiement>",
    "mistral": "mistral-small-latest",
    "groq": "llama-3.3-70b-versatile",
    "openrouter": "openai/gpt-4.1-mini",
    "gemini": "gemini-2.5-flash",
    "anthropic": "claude-sonnet-4-5",
    "albert": "",
    "ollama": "llama3.2",
    "openwebui": "",
    "custom": "",
}

NO_KEY_PROVIDERS = {"ollama", "openwebui"}
OPEN_TICKET_CODES = ("new", "to_qualify", "in_progress", "waiting_user", "waiting_provider")
ASSET_STATUS_LABELS = {
    "in_service": "en service",
    "in_stock": "en stock",
    "maintenance": "en maintenance",
    "broken": "en panne",
    "to_renew": "à renouveler",
    "retired": "réformé",
}


@dataclass(frozen=True)
class AiConfig:
    enabled: bool
    provider: str
    base_url: str
    model: str
    api_key: str
    temperature: float
    max_tokens: int
    timeout_seconds: int
    include_fleet_context: bool

    @property
    def ready(self) -> bool:
        if not self.base_url.strip() or not self.model.strip():
            return False
        return bool(self.api_key) or self.provider in NO_KEY_PROVIDERS

    @property
    def configured(self) -> bool:
        return self.enabled and self.ready


def _value(db: Session, key: str, default: object = "") -> object:
    setting = db.get(Setting, key)
    if setting is None or setting.value_json is None:
        return default
    try:
        return json.loads(setting.value_json)
    except json.JSONDecodeError:
        return setting.value_json


def _set_value(
    db: Session,
    key: str,
    value: object,
    *,
    is_secret: bool = False,
    description: str | None = None,
) -> None:
    setting = db.get(Setting, key)
    if setting is None:
        setting = Setting(
            key=key,
            category="ai",
            is_secret=is_secret,
            description=description,
        )
        db.add(setting)
    setting.value_json = json.dumps(value, ensure_ascii=False)
    setting.is_secret = is_secret


def get_config(db: Session) -> AiConfig:
    provider = str(_value(db, "ai.provider", "openai") or "openai")
    encrypted = str(_value(db, "ai.api_key_encrypted", "") or "")
    base_url = str(
        _value(db, "ai.base_url", DEFAULT_BASE_URLS.get(provider, "")) or ""
    ).strip()
    model = str(_value(db, "ai.model", DEFAULT_MODELS.get(provider, "")) or "").strip()
    return AiConfig(
        enabled=bool(_value(db, "ai.enabled", False)),
        provider=provider,
        base_url=base_url,
        model=model,
        api_key=(decrypt_secret(encrypted) or "") if encrypted else "",
        temperature=float(str(_value(db, "ai.temperature", 0.2) or 0.2)),
        max_tokens=int(str(_value(db, "ai.max_tokens", 1200) or 1200)),
        timeout_seconds=int(str(_value(db, "ai.timeout_seconds", 180) or 180)),
        include_fleet_context=bool(_value(db, "ai.include_fleet_context", True)),
    )


def get_settings(db: Session) -> AiConfigRead:
    config = get_config(db)
    return AiConfigRead(
        enabled=config.enabled,
        provider=config.provider,
        base_url=config.base_url,
        model=config.model,
        api_key_set=bool(config.api_key),
        temperature=config.temperature,
        max_tokens=config.max_tokens,
        timeout_seconds=config.timeout_seconds,
        include_fleet_context=config.include_fleet_context,
        configured=config.configured,
    )


def get_status(db: Session) -> AiStatusRead:
    config = get_config(db)
    return AiStatusRead(
        enabled=config.enabled,
        configured=config.configured,
        provider=config.provider,
        model=config.model,
    )


def update_settings(
    db: Session,
    payload: AiConfigUpdate,
    *,
    actor: User,
    request: Request | None = None,
) -> AiConfigRead:
    base_url = payload.base_url.strip() or DEFAULT_BASE_URLS.get(payload.provider, "")
    model = payload.model.strip() or DEFAULT_MODELS.get(payload.provider, "")
    if payload.enabled and (not base_url or not model):
        raise ValidationAppError(
            "Renseignez l'URL de base et le modèle pour activer l'assistant."
        )
    if payload.enabled and payload.provider not in NO_KEY_PROVIDERS and not payload.api_key:
        existing = str(_value(db, "ai.api_key_encrypted", "") or "")
        if not existing:
            raise ValidationAppError(
                "Renseignez la clé d'API du fournisseur pour activer l'assistant."
            )
    before = get_settings(db).model_dump()
    _set_value(db, "ai.enabled", payload.enabled)
    _set_value(db, "ai.provider", payload.provider)
    _set_value(db, "ai.base_url", base_url)
    _set_value(db, "ai.model", model)
    _set_value(db, "ai.temperature", payload.temperature)
    _set_value(db, "ai.max_tokens", payload.max_tokens)
    _set_value(db, "ai.timeout_seconds", payload.timeout_seconds)
    _set_value(db, "ai.include_fleet_context", payload.include_fleet_context)
    if payload.api_key:
        _set_value(
            db,
            "ai.api_key_encrypted",
            encrypt_secret(payload.api_key) or "",
            is_secret=True,
            description="Clé d'API du fournisseur IA, chiffrée",
        )
    write_audit(
        db,
        module="ai",
        action="ai_settings_updated",
        actor=actor,
        entity_type="setting",
        entity_id="ai",
        entity_label="Configuration assistant IA",
        before=before,
        after={
            "enabled": payload.enabled,
            "provider": payload.provider,
            "model": model,
            "api_key_changed": bool(payload.api_key),
            "include_fleet_context": payload.include_fleet_context,
        },
        request=request,
    )
    db.commit()
    return get_settings(db)


def _fleet_context(db: Session) -> str:
    today = date.today()
    now = datetime.now(UTC)
    lines: list[str] = [f"Contexte du parc au {today:%d/%m/%Y} :"]

    total_assets = int(
        db.scalar(
            select(func.count())
            .select_from(Asset)
            .where(Asset.archived_at.is_(None))
        )
        or 0
    )
    status_rows = db.execute(
        select(Asset.status, func.count(Asset.id))
        .where(Asset.archived_at.is_(None))
        .group_by(Asset.status)
    ).all()
    status_text = ", ".join(
        f"{ASSET_STATUS_LABELS.get(status, status)} : {count}"
        for status, count in status_rows
    )
    category_rows = db.execute(
        select(AssetCategory.name, func.count(Asset.id))
        .join(Asset, Asset.category_id == AssetCategory.id)
        .where(Asset.archived_at.is_(None))
        .group_by(AssetCategory.name)
        .order_by(func.count(Asset.id).desc())
        .limit(8)
    ).all()
    category_text = ", ".join(f"{name} : {count}" for name, count in category_rows)
    lines.append(f"- Équipements actifs : {total_assets}.")
    if status_text:
        lines.append(f"- Répartition par statut : {status_text}.")
    if category_text:
        lines.append(f"- Répartition par catégorie : {category_text}.")

    broken = db.scalars(
        select(Asset)
        .where(Asset.archived_at.is_(None), Asset.status == "broken")
        .order_by(Asset.updated_at.desc())
        .limit(8)
    ).all()
    if broken:
        lines.append(
            "- Équipements en panne : "
            + ", ".join(f"{asset.asset_tag} ({asset.name})" for asset in broken)
            + "."
        )
    renew = db.scalars(
        select(Asset)
        .where(Asset.archived_at.is_(None), Asset.status == "to_renew")
        .order_by(Asset.updated_at.desc())
        .limit(8)
    ).all()
    if renew:
        lines.append(
            "- À renouveler : "
            + ", ".join(f"{asset.asset_tag} ({asset.name})" for asset in renew)
            + "."
        )
    warranty = db.scalars(
        select(Asset)
        .where(
            Asset.archived_at.is_(None),
            Asset.warranty_end.is_not(None),
            Asset.warranty_end >= today,
            Asset.warranty_end <= today + timedelta(days=180),
        )
        .order_by(Asset.warranty_end.asc())
        .limit(10)
    ).all()
    if warranty:
        lines.append(
            "- Garanties à moins de 180 jours : "
            + ", ".join(
                f"{asset.asset_tag} ({asset.warranty_end:%d/%m/%Y})"
                for asset in warranty
            )
            + "."
        )

    software_total = int(
        db.scalar(select(func.count()).select_from(AssetSoftware)) or 0
    )
    hosts_with_updates = int(
        db.scalar(
            select(func.count(func.distinct(AssetSoftware.asset_id))).where(
                AssetSoftware.update_available.is_(True)
            )
        )
        or 0
    )
    update_rows = db.execute(
        select(AssetSoftware.package_name, func.count(AssetSoftware.id))
        .where(AssetSoftware.update_available.is_(True))
        .group_by(AssetSoftware.package_name)
        .order_by(func.count(AssetSoftware.id).desc())
        .limit(8)
    ).all()
    if software_total:
        lines.append(
            f"- Logiciels suivis : {software_total} installation(s), "
            f"{hosts_with_updates} poste(s) avec mise(s) à jour."
        )
    if update_rows:
        lines.append(
            "- Mises à jour WAPT en attente : "
            + ", ".join(f"{name} ({count} poste(s))" for name, count in update_rows)
            + "."
        )

    open_tickets = int(
        db.scalar(
            select(func.count())
            .select_from(Ticket)
            .join(TicketStatus)
            .where(TicketStatus.code.in_(OPEN_TICKET_CODES))
        )
        or 0
    )
    overdue_tickets = int(
        db.scalar(
            select(func.count())
            .select_from(Ticket)
            .join(TicketStatus)
            .where(
                TicketStatus.code.in_(OPEN_TICKET_CODES),
                Ticket.due_at.is_not(None),
                Ticket.due_at < now,
            )
        )
        or 0
    )
    if open_tickets or overdue_tickets:
        lines.append(
            f"- Demandes IT ouvertes : {open_tickets}, dont {overdue_tickets} en retard."
        )

    contracts = db.scalars(
        select(Contract)
        .where(
            Contract.status.in_(("active", "expiring")),
            Contract.end_date.is_not(None),
            Contract.end_date >= today,
            Contract.end_date <= today + timedelta(days=90),
        )
        .order_by(Contract.end_date.asc())
        .limit(6)
    ).all()
    if contracts:
        lines.append(
            "- Contrats à échéance sous 90 jours : "
            + ", ".join(
                f"{contract.reference} ({contract.end_date:%d/%m/%Y})"
                for contract in contracts
            )
            + "."
        )

    shares = db.scalars(
        select(NetworkShare)
        .where(
            NetworkShare.is_active.is_(True),
            NetworkShare.last_status.in_(("warning", "critical", "error")),
        )
        .limit(5)
    ).all()
    if shares:
        lines.append(
            "- Partages réseau en alerte : "
            + ", ".join(share.name for share in shares)
            + "."
        )

    text = "\n".join(lines)
    return text[:4500]


def _truncate(value: str | None, limit: int = 1500) -> str:
    if not value:
        return ""
    text = value.strip()
    return text if len(text) <= limit else f"{text[:limit]}…"


def _users_by_ids(db: Session, ids: list[Any]) -> list[User]:
    if not ids:
        return []
    rows = db.scalars(select(User).where(User.id.in_(ids))).all()
    by_id = {row.id: row for row in rows}
    return [by_id[item] for item in ids if item in by_id]


def _asset_context(db: Session, asset: Asset) -> str:
    assigned = asset.assigned_agent
    lines = [
        "Contexte ciblé — Équipement :",
        f"- Inventaire : {asset.asset_tag}.",
        f"- Nom : {asset.name}.",
        f"- Nom machine : {asset.hostname or '—'}.",
        f"- Catégorie : {asset.category.name if asset.category else 'non précisée'}.",
        f"- Statut : {ASSET_STATUS_LABELS.get(asset.status, asset.status)}.",
        f"- Marque / modèle : {asset.brand or '—'} / {asset.model or '—'}.",
        f"- Numéro de série : {asset.serial_number or '—'}.",
        f"- Système : {asset.os_name or '—'} {asset.os_version or ''}.",
        f"- IP / MAC : {asset.ip_address or '—'} / {asset.mac_address or '—'}.",
        (
            f"- Affecté à : {assigned.first_name} {assigned.last_name}."
            if assigned
            else "- Affectation : non affecté."
        ),
        f"- Service : {asset.service.name if asset.service else '—'}.",
        f"- Site : {asset.location.name if asset.location else '—'}.",
        f"- Dernier utilisateur WAPT : {asset.wapt_last_user or '—'}.",
        f"- Dernière connexion : {asset.wapt_last_seen or '—'}.",
        f"- Garantie : {asset.warranty_end:%d/%m/%Y}" if asset.warranty_end else "- Garantie : non renseignée.",
        f"- Critique : {'oui' if asset.is_critical else 'non'}.",
    ]
    updates = db.scalars(
        select(AssetSoftware)
        .where(
            AssetSoftware.asset_id == asset.id,
            AssetSoftware.update_available.is_(True),
        )
        .order_by(AssetSoftware.package_name)
        .limit(15)
    ).all()
    if updates:
        lines.append("- Mises à jour WAPT en attente :")
        for item in updates:
            lines.append(
                f"  - {item.package_name} : {item.package_version or '—'} "
                f"→ {item.available_version or '—'}."
            )
    else:
        lines.append("- Aucune mise à jour WAPT en attente connue.")
    if asset.comments:
        lines.append(f"- Commentaires : {_truncate(asset.comments, 500)}")
    return "\n".join(lines)


def _ticket_context(db: Session, ticket: Ticket) -> str:
    requester = ticket.requester_agent
    lines = [
        "Contexte ciblé — Demande IT :",
        f"- Référence : {ticket.reference}.",
        f"- Sujet : {ticket.subject}.",
        f"- Statut : {ticket.status.name if ticket.status else '—'}.",
        f"- Priorité : {ticket.priority.name if ticket.priority else '—'}.",
        f"- Catégorie : {ticket.category.name if ticket.category else '—'}.",
        f"- Origine : {ticket.source}.",
        (
            f"- Demandeur : {requester.first_name} {requester.last_name}."
            if requester
            else "- Demandeur : non précisé."
        ),
        f"- Service : {ticket.service.name if ticket.service else '—'}.",
        (
            f"- Assigné à : {ticket.assignee.first_name} {ticket.assignee.last_name}."
            if ticket.assignee
            else "- Assigné à : personne."
        ),
        f"- Ouverte le : {ticket.opened_at:%d/%m/%Y %H:%M}.",
        f"- Échéance : {ticket.due_at:%d/%m/%Y %H:%M}." if ticket.due_at else "- Échéance : non renseignée.",
        f"- Temps passé : {ticket.time_spent_minutes} minutes.",
        f"- Description : {_truncate(ticket.description, 1800) or '—'}",
    ]
    assets = db.scalars(
        select(Asset)
        .join(TicketAsset, TicketAsset.asset_id == Asset.id)
        .where(TicketAsset.ticket_id == ticket.id)
        .limit(5)
    ).all()
    if assets:
        lines.append(
            "- Équipements liés : "
            + ", ".join(f"{asset.asset_tag} ({asset.name})" for asset in assets)
            + "."
        )
    comments = db.scalars(
        select(TicketComment)
        .where(TicketComment.ticket_id == ticket.id)
        .order_by(TicketComment.created_at.desc())
        .limit(4)
    ).all()
    if comments:
        lines.append("- Derniers commentaires :")
        for comment in reversed(comments):
            author = db.get(User, comment.author_user_id) if comment.author_user_id else None
            author_name = (
                f"{author.first_name} {author.last_name}" if author else "Utilisateur"
            )
            lines.append(
                f"  - {author_name} ({comment.created_at:%d/%m/%Y}) : "
                f"{_truncate(comment.body, 400)}"
            )
    return "\n".join(lines)


def _meeting_context(db: Session, meeting: Meeting) -> str:
    participants = _users_by_ids(db, meeting.participant_user_ids)
    points = db.scalars(
        select(MeetingPoint)
        .where(MeetingPoint.meeting_id == meeting.id)
        .order_by(MeetingPoint.status, MeetingPoint.due_date)
        .limit(12)
    ).all()
    lines = [
        "Contexte ciblé — Réunion :",
        f"- Titre : {meeting.title}.",
        f"- Type : {meeting.meeting_type}.",
        f"- Date : {meeting.scheduled_at:%d/%m/%Y %H:%M}.",
        f"- Durée : {meeting.duration_minutes} minutes.",
        f"- Statut : {meeting.status}.",
        (
            "- Participants : "
            + ", ".join(f"{user.first_name} {user.last_name}" for user in participants)
            + "."
            if participants
            else "- Participants : non précisés."
        ),
        f"- Ordre du jour : {_truncate(meeting.agenda, 1200) or '—'}",
        f"- Compte rendu : {_truncate(meeting.notes, 1800) or '—'}",
        f"- Décisions : {_truncate(meeting.decisions, 1200) or '—'}",
    ]
    if points:
        lines.append("- Points de suivi :")
        for point in points:
            lines.append(f"  - [{point.status}] {point.title} — priorité {point.priority}.")
    return "\n".join(lines)


def _training_context(db: Session, training: Training) -> str:
    participants = db.scalars(
        select(Agent).where(Agent.id.in_(training.participant_agent_ids))
    ).all()
    return "\n".join(
        [
            "Contexte ciblé — Formation :",
            f"- Titre : {training.title}.",
            f"- Organisme : {training.provider or '—'}.",
            f"- Catégorie : {training.category or '—'}.",
            f"- Statut : {training.status}.",
            f"- Dates : {training.start_date or '—'} → {training.end_date or '—'}.",
            f"- Durée : {training.duration_hours or '—'} heures.",
            f"- Obligatoire : {'oui' if training.mandatory else 'non'}.",
            f"- Coût : {training.cost or '—'}.",
            (
                "- Participants : "
                + ", ".join(
                    f"{agent.first_name} {agent.last_name}" for agent in participants
                )
                + "."
                if participants
                else "- Participants : aucun."
            ),
            f"- Description : {_truncate(training.description, 1200) or '—'}",
            f"- Notes : {_truncate(training.notes, 800) or '—'}",
        ]
    )


def _communication_context(db: Session, communication: Communication) -> str:
    return "\n".join(
        [
            "Contexte ciblé — Communication :",
            f"- Titre : {communication.title}.",
            f"- Catégorie : {communication.category}.",
            f"- Statut : {communication.status}.",
            f"- Canal : {communication.channel}.",
            f"- Audience : {communication.audience}.",
            f"- Publiée le : {communication.published_at or '—'}.",
            f"- Contenu : {_truncate(communication.body, 2200)}",
        ]
    )


def _context_block(
    db: Session, context: AiContext | None, actor: User
) -> str | None:
    if context is None:
        return None
    permission = {
        "asset": "assets.read",
        "ticket": "tickets.read",
        "meeting": "meetings.read",
        "training": "trainings.read",
        "communication": "communications.read",
    }[context.type]
    if not has_permission(actor, permission):
        raise PermissionDeniedError(
            "Votre rôle ne permet pas d'utiliser ce contexte avec l'assistant."
        )
    if context.type == "asset":
        asset = db.get(Asset, context.id)
        if asset is None:
            raise ValidationAppError("Équipement introuvable.")
        return _asset_context(db, asset)
    if context.type == "ticket":
        ticket = db.get(Ticket, context.id)
        if ticket is None:
            raise ValidationAppError("Demande introuvable.")
        return _ticket_context(db, ticket)
    if context.type == "meeting":
        meeting = db.get(Meeting, context.id)
        if meeting is None:
            raise ValidationAppError("Réunion introuvable.")
        return _meeting_context(db, meeting)
    if context.type == "training":
        training = db.get(Training, context.id)
        if training is None:
            raise ValidationAppError("Formation introuvable.")
        return _training_context(db, training)
    communication = db.get(Communication, context.id)
    if communication is None:
        raise ValidationAppError("Communication introuvable.")
    return _communication_context(db, communication)


SYSTEM_PROMPT = (
    "Tu es l'assistant IA de SI PILOT, un outil de gestion du parc informatique. "
    "Tu aides les équipes IT à analyser le parc, les demandes, les logiciels WAPT, les "
    "contrats, le budget, la sécurité et les échéances. "
    "Réponds en français, de façon concise, structurée et concrète. "
    "Appuie-toi uniquement sur le contexte fourni et sur les informations de la conversation. "
    "Si une information manque, dis-le clairement et indique où la trouver dans l'application. "
    "Tu ne modifies jamais les données : tu peux proposer des actions, mais l'utilisateur doit "
    "les valider dans SI PILOT. Ne divulgue aucun secret, mot de passe ou clé d'API. "
    "Pour les listes de postes, cite les noms machine et numéros d'inventaire fournis. "
    "Lorsque l'utilisateur demande explicitement de créer une action de suivi, une demande IT, "
    "une réunion, une communication, un devis, un bon de commande ou un document, tu peux joindre à la fin "
    "de ta réponse un bloc de ce type :\n"
    "```action\n"
    '{"type": "create_action", "title": "...", "description": "...", '
    '"priority": "medium", "due_date": "AAAA-MM-JJ"}\n'
    "```\n"
    "Types autorisés : create_action, create_ticket, create_meeting, create_communication, "
    "create_quote, create_purchase_order, create_document. "
    "Pour create_ticket, ajoute category parmi hardware, software, network, telephony, "
    "messaging, accounts, security, printing. Pour create_meeting, ajoute scheduled_at en "
    "ISO 8601 et éventuellement duration_minutes et location. "
    "Pour create_quote et create_purchase_order, ajoute supplier_name, éventuellement reference, "
    "amount_ht, amount_ttc, vat_rate, expected_date (validité du devis ou livraison prévue) "
    "et source_quote_reference pour convertir un devis existant. "
    "Pour create_document, ajoute content avec le texte complet, category parmi procedure, "
    "user_guide, technical_sheet, configuration, minutes, security, et éventuellement description. "
    "Le numéro d'engagement est OBLIGATOIRE pour create_purchase_order : ne l'invente jamais. "
    "S'il n'est pas fourni par l'utilisateur, ne propose pas l'action et demande-le d'abord. "
    "Lorsque des sources documentaires sont fournies, appuie-toi dessus et cite leurs titres. "
    "Tu ne dois jamais affirmer que l'action est créée : l'utilisateur devra la confirmer. "
    "Ne propose qu'une seule action par réponse et n'invente pas de date précise."
)


def _provider_url(config: AiConfig) -> str:
    base = config.base_url.rstrip("/")
    if config.provider == "azure_openai":
        url = f"{base}/chat/completions" if not base.endswith("/chat/completions") else base
        if "api-version=" not in url:
            url += "?api-version=2024-02-15-preview"
        return url
    if config.provider == "anthropic":
        return f"{base}/messages" if not base.endswith("/messages") else base
    return f"{base}/chat/completions" if not base.endswith("/chat/completions") else base


def _extract_openai_content(payload: dict[str, Any]) -> str:
    try:
        message = payload["choices"][0]["message"]
        content = message.get("content")
    except (KeyError, IndexError, TypeError) as exc:
        raise ValidationAppError(
            "La réponse du fournisseur IA ne contient pas de texte exploitable."
        ) from exc
    if isinstance(content, str) and content.strip():
        return content.strip()
    if isinstance(content, list):
        parts = [
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict)
        ]
        text = "\n".join(part for part in parts if part).strip()
        if text:
            return text
    if isinstance(message, dict) and message.get("reasoning"):
        raise ValidationAppError(
            "Le modèle a consommé sa limite de jetons en raisonnement sans produire de réponse. "
            "Augmentez la limite de jetons ou choisissez un modèle non raisonneur."
        )
    raise ValidationAppError(
        "La réponse du fournisseur IA ne contient pas de texte exploitable."
    )


def _http_timeout(config: AiConfig) -> httpx.Timeout:
    return httpx.Timeout(
        connect=10.0,
        read=float(config.timeout_seconds),
        write=60.0,
        pool=10.0,
    )


def _provider_error(
    config: AiConfig, exc: httpx.HTTPError, label: str
) -> ValidationAppError:
    if isinstance(exc, httpx.ConnectTimeout):
        return ValidationAppError(
            f"Connexion à {label} impossible : délai de connexion dépassé "
            f"({config.base_url}). Vérifiez l'URL et l'accès réseau."
        )
    if isinstance(exc, httpx.ReadTimeout):
        return ValidationAppError(
            f"{label} n'a pas répondu dans le délai de {config.timeout_seconds} s "
            f"({config.provider} · {config.model}). Réessayez, ou augmentez le délai "
            "dans Administration → Assistant IA."
        )
    return ValidationAppError(f"Connexion à {label} impossible : {exc}")


def _complete_ollama(
    config: AiConfig, messages: list[dict[str, str]], token_limit: int
) -> tuple[str, dict[str, int] | None]:
    base = config.base_url.rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    url = f"{base}/api/chat"
    payload = {
        "model": config.model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {
            "temperature": config.temperature,
            "num_predict": token_limit,
        },
    }
    try:
        with httpx.Client(timeout=_http_timeout(config), follow_redirects=True) as client:
            response = client.post(url, json=payload)
    except httpx.HTTPError as exc:
        raise _provider_error(config, exc, "Le serveur Ollama") from exc
    if response.status_code >= 400:
        detail = response.text[:400].strip()
        raise ValidationAppError(
            f"Ollama a répondu {response.status_code} : {detail}"
        )
    try:
        data = response.json()
    except ValueError as exc:
        raise ValidationAppError("Ollama a renvoyé une réponse non JSON.") from exc
    message = data.get("message") if isinstance(data, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        if isinstance(message, dict) and message.get("reasoning"):
            raise ValidationAppError(
                "Le modèle a produit uniquement du raisonnement. Augmentez la limite de jetons "
                "ou utilisez un modèle non raisonneur."
            )
        raise ValidationAppError("Ollama n'a pas renvoyé de texte exploitable.")
    usage: dict[str, int] | None = None
    prompt_tokens = data.get("prompt_eval_count")
    completion_tokens = data.get("eval_count")
    if isinstance(prompt_tokens, (int, float)) or isinstance(
        completion_tokens, (int, float)
    ):
        usage = {
            "prompt_tokens": int(prompt_tokens or 0),
            "completion_tokens": int(completion_tokens or 0),
            "total_tokens": int((prompt_tokens or 0) + (completion_tokens or 0)),
        }
    return content.strip(), usage


def _complete(
    config: AiConfig,
    messages: list[dict[str, str]],
    *,
    max_tokens: int | None = None,
) -> tuple[str, dict[str, int] | None]:
    if not config.ready:
        raise ValidationAppError(
            "L'assistant IA n'est pas configuré. Renseignez le fournisseur, l'URL, "
            "le modèle et la clé dans Administration → Assistant IA."
        )
    token_limit = max_tokens or config.max_tokens
    if config.provider == "ollama":
        return _complete_ollama(config, messages, token_limit)
    url = _provider_url(config)
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if config.provider == "azure_openai":
        headers["api-key"] = config.api_key
    elif config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"

    if config.provider == "anthropic":
        headers["x-api-key"] = config.api_key
        headers["anthropic-version"] = "2023-06-01"
        system_parts = [
            message["content"] for message in messages if message["role"] == "system"
        ]
        conversation = [
            {"role": message["role"], "content": message["content"]}
            for message in messages
            if message["role"] in {"user", "assistant"}
        ]
        body: dict[str, Any] = {
            "model": config.model,
            "max_tokens": token_limit,
            "temperature": config.temperature,
            "messages": conversation,
        }
        if system_parts:
            body["system"] = "\n\n".join(system_parts)
    else:
        body = {
            "model": config.model,
            "messages": messages,
            "temperature": config.temperature,
            "max_tokens": token_limit,
        }

    try:
        with httpx.Client(timeout=_http_timeout(config), follow_redirects=True) as client:
            response = client.post(url, headers=headers, json=body)
    except httpx.HTTPError as exc:
        raise _provider_error(config, exc, "Le fournisseur IA") from exc
    if response.status_code >= 400:
        detail = response.text[:400].strip()
        raise ValidationAppError(
            f"Le fournisseur IA a répondu {response.status_code} : {detail}"
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValidationAppError(
            "Le fournisseur IA a renvoyé une réponse non JSON."
        ) from exc

    if config.provider == "anthropic":
        blocks = payload.get("content")
        if not isinstance(blocks, list):
            raise ValidationAppError(
                "La réponse du fournisseur IA ne contient pas de texte exploitable."
            )
        text = "\n".join(
            str(block.get("text", ""))
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        ).strip()
        if not text:
            raise ValidationAppError(
                "La réponse du fournisseur IA ne contient pas de texte exploitable."
            )
    else:
        text = _extract_openai_content(payload)

    usage_raw = payload.get("usage")
    usage: dict[str, int] | None = None
    if isinstance(usage_raw, dict):
        usage = {
            str(key): int(value)
            for key, value in usage_raw.items()
            if isinstance(value, (int, float))
        }
    return text, usage


def _record_run(
    db: Session,
    *,
    actor: User,
    request_summary: str,
    include_context: bool,
    status: str,
    duration_ms: int,
    context: AiContext | None = None,
    tools_used: list[str] | None = None,
    response_text: str | None = None,
    http_status: int | None = None,
    error_code: str | None = None,
    feature_code: str = "assistant_chat",
) -> None:
    run = AiRun(
        user_id=actor.id,
        feature_code=feature_code,
        scope_json=json.dumps(
            {
                "include_fleet_context": include_context,
                "context": context.model_dump(mode="json") if context else None,
                "tools_used": tools_used or [],
            }
        ),
        request_summary=request_summary[:500],
        response_text=response_text[:8000] if response_text else None,
        status=status,
        http_status=http_status,
        duration_ms=duration_ms,
        error_code=error_code,
    )
    db.add(run)
    db.commit()


def list_runs(db: Session, *, actor: User, limit: int = 20) -> list[AiRunRead]:
    rows = db.scalars(
        select(AiRun)
        .where(AiRun.user_id == actor.id)
        .order_by(AiRun.created_at.desc())
        .limit(min(max(limit, 1), 100))
    ).all()
    return [
        AiRunRead(
            id=row.id,
            feature_code=row.feature_code,
            status=row.status,
            request_summary=row.request_summary,
            duration_ms=row.duration_ms,
            created_at=row.created_at,
        )
        for row in rows
    ]


def list_models(db: Session) -> AiModelsResponse:
    config = get_config(db)
    if not config.ready:
        raise ValidationAppError(
            "Renseignez l'URL, le modèle et la clé d'API avant de charger les modèles."
        )
    provider = config.provider
    if provider == "azure_openai":
        return AiModelsResponse(
            provider=provider,
            models=[config.model] if config.model else [],
            message=(
                "Azure OpenAI expose les déploiements : saisissez le nom du déploiement "
                "dans le champ Modèle."
            ),
        )
    base = config.base_url.rstrip("/")
    headers = {"Accept": "application/json"}
    url = f"{base}/models"
    if provider == "ollama":
        root = base[:-3] if base.endswith("/v1") else base
        url = f"{root}/api/tags"
    elif provider == "anthropic":
        headers["x-api-key"] = config.api_key
        headers["anthropic-version"] = "2023-06-01"
    elif provider == "azure_openai":
        headers["api-key"] = config.api_key
    else:
        headers["Authorization"] = f"Bearer {config.api_key}"
    try:
        with httpx.Client(timeout=20, follow_redirects=True) as client:
            response = client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        raise ValidationAppError(f"Impossible de charger les modèles : {exc}") from exc
    if response.status_code >= 400:
        raise ValidationAppError(
            f"Le fournisseur a refusé la liste des modèles ({response.status_code}) : "
            f"{response.text[:300].strip()}"
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValidationAppError("Le fournisseur a renvoyé une réponse non JSON.") from exc
    models: list[str] = []
    if isinstance(payload, dict):
        if isinstance(payload.get("data"), list):
            for item in payload["data"]:
                if isinstance(item, dict):
                    value = item.get("id") or item.get("name") or item.get("model")
                    if value:
                        models.append(str(value))
        if isinstance(payload.get("models"), list):
            for item in payload["models"]:
                if isinstance(item, dict):
                    value = item.get("name") or item.get("model") or item.get("id")
                    if value:
                        models.append(str(value))
                elif isinstance(item, str):
                    models.append(item)
    unique = sorted({model for model in models if model})
    return AiModelsResponse(
        provider=provider,
        models=unique[:200],
        message=f"{len(unique)} modèle(s) disponible(s).",
    )


def test_connection(
    db: Session, *, actor: User, request: Request | None = None
) -> AiTestResponse:
    config = get_config(db)
    started = time.perf_counter()
    try:
        text, _ = _complete(
            config,
            [
                {
                    "role": "user",
                    "content": "Réponds uniquement par le mot OK.",
                }
            ],
            max_tokens=512,
        )
    except ValidationAppError:
        raise
    latency = round((time.perf_counter() - started) * 1000)
    write_audit(
        db,
        module="ai",
        action="ai_connection_tested",
        actor=actor,
        entity_type="ai",
        entity_id="connection",
        entity_label=f"{config.provider} — {config.model}",
        after={"latency_ms": latency},
        request=request,
    )
    db.commit()
    return AiTestResponse(
        ok=True,
        message=f"Connexion IA réussie en {latency} ms.",
        model=config.model,
        latency_ms=latency,
    )


ACTION_PATTERN = re.compile(r"```action\s*(\{.*?\})\s*```", re.DOTALL)

SUGGESTION_MAP: dict[str, list[str]] = {
    "daily_briefing": [
        "Détaille les contrôles en échec.",
        "Quels tickets sont en retard ?",
        "Prépare un plan d'action pour aujourd'hui.",
    ],
    "monthly_report_summary": [
        "Rédige une synthèse pour la direction.",
        "Quels sont les points d'attention du mois ?",
        "Prépare le rapport d'exploitation PDF.",
    ],
    "veeam_backup_status": [
        "Quels jobs sont en échec ?",
        "Reste-t-il assez d'espace sur les dépôts ?",
        "Quelles sauvegardes sont trop anciennes ?",
    ],
    "tickets_overdue": [
        "Propose une priorisation des demandes en retard.",
        "Rédige un message de relance.",
    ],
    "tickets_open": [
        "Quelles demandes sont les plus urgentes ?",
        "Rédige une réponse pour la demande principale.",
    ],
    "assets_renewal": [
        "Prépare un plan de renouvellement.",
        "Quels postes sont hors garantie ?",
    ],
    "commercial_overview": [
        "Quels devis sont en attente de conversion ?",
        "Quels bons de commande n'ont pas de numéro d'engagement ?",
        "Quelles livraisons sont en retard ?",
        "Prépare un point d'achat pour la direction.",
    ],
    "network_discovery": [
        "Quels équipements ajouter en priorité ?",
        "Quels hôtes sont déjà connus ?",
    ],
    "onboarding_briefing": [
        "Quelles arrivées sont incomplètes ?",
        "Prépare la checklist d'arrivée.",
    ],
    "rgpd_overview": [
        "Quels traitements sont à revue ?",
        "Prépare une analyse d'impact.",
        "Propose des durées de conservation.",
    ],
    "search_documents": [
        "Cite les documents sources.",
        "Génère une procédure à partir de ces documents.",
        "Quels documents sont obsolètes ?",
    ],
    "document_consistency": [
        "Quels documents sont sans version ?",
        "Quels doublons documentaires corriger ?",
        "Prépare un plan de mise à jour.",
    ],
    "procedure_sources": [
        "Rédige une procédure à partir de ces tickets.",
        "Quelles étapes récurrentes identifier ?",
        "Propose une checklist de résolution.",
    ],
    "day_overview": [
        "Organise ma journée par priorité.",
        "Prépare mes déplacements.",
        "Quels créneaux libres puis-je utiliser ?",
    ],
}

DEFAULT_SUGGESTIONS = [
    "Fais-moi le briefing du jour.",
    "Quels sont les points d'attention cette semaine ?",
    "Prépare une synthèse pour la direction.",
]


def _extract_actions(answer: str) -> tuple[str, list[AiActionProposal]]:
    actions: list[AiActionProposal] = []
    blocks = ACTION_PATTERN.findall(answer)
    clean = ACTION_PATTERN.sub("", answer).strip()
    for raw in blocks[:2]:
        try:
            payload = json.loads(raw)
            actions.append(AiActionProposal.model_validate(payload))
        except (json.JSONDecodeError, ValueError, TypeError):
            continue
    if not clean and actions:
        clean = "Je peux créer cette action de suivi. Confirmez-vous la création ?"
    return clean or answer.strip(), actions


def _suggestions(tools_used: list[str]) -> list[str]:
    suggestions: list[str] = []
    for tool in tools_used:
        suggestions.extend(SUGGESTION_MAP.get(tool, []))
    suggestions.extend(DEFAULT_SUGGESTIONS)
    unique: list[str] = []
    for item in suggestions:
        if item not in unique:
            unique.append(item)
    return unique[:3]


def compose_text(
    db: Session,
    payload: AiComposeRequest,
    *,
    actor: User,
    request: Request | None = None,
) -> AiComposeResponse:
    config = get_config(db)
    if not config.enabled or not config.ready:
        raise ValidationAppError(
            "L'assistant IA doit être activé et configuré pour proposer un texte."
        )
    kind_labels = {
        "ticket": "demande IT",
        "communication": "communication interne",
        "meeting": "réunion",
        "intervention": "intervention technique",
        "project": "projet",
        "contract": "contrat",
        "generic": "document",
    }
    field_labels = {
        "description": "description",
        "body": "contenu",
        "agenda": "ordre du jour",
        "notes": "notes",
        "summary": "résumé",
        "title": "titre",
    }
    field_rules = {
        "ticket": (
            "Rédige une description de demande IT structurée et factuelle. "
            "Présente le contexte, le problème observé, l'impact et les informations "
            "manquantes. N'invente aucun fait et ne promets aucune résolution."
        ),
        "communication": (
            "Rédige un message de communication interne professionnel, clair et prêt à "
            "envoyer. Commence par une phrase de contexte, explique le changement ou "
            "l'information, puis indique l'action attendue et les contacts utiles."
        ),
        "meeting": (
            "Rédige un ordre du jour de réunion numéroté, avec 4 à 8 points et des durées "
            "indicatives. Reste concret et orienté décisions."
        ),
        "intervention": (
            "Rédige un compte rendu d'intervention technique : constat, actions réalisées, "
            "résultat et suites éventuelles. Reste factuel."
        ),
        "project": (
            "Rédige un cadrage de projet synthétique : objectif, périmètre, livrables, "
            "risques et prochaines étapes."
        ),
        "contract": (
            "Rédige une note de contrat claire : objet, engagements, points de vigilance "
            "et échéances."
        ),
        "generic": (
            "Rédige un texte professionnel clair, structuré et directement utilisable."
        ),
    }
    length_rules = {
        "short": "Sois concis : 2 à 4 phrases ou 3 à 5 puces.",
        "medium": "Vise un texte de longueur moyenne : 5 à 10 phrases ou 4 à 6 puces.",
        "long": "Développe davantage : 10 à 18 phrases ou 6 à 9 puces.",
    }
    tone_rules = {
        "professional": "Ton professionnel, neutre et courtois.",
        "friendly": "Ton chaleureux et accessible, sans familiarité excessive.",
        "direct": "Ton direct et opérationnel, sans détour.",
        "technical": "Ton technique et précis, adapté à une équipe informatique.",
    }
    rule = field_rules.get(payload.kind, field_rules["generic"])
    if payload.kind == "meeting" and payload.field == "summary":
        rule = (
            "Rédige un compte rendu de réunion synthétique : décisions, actions, "
            "responsables et échéances. Reste factuel et n'invente aucun élément."
        )
    elif payload.kind == "project" and payload.field == "summary":
        rule = (
            "Rédige des objectifs de projet mesurables et priorisés, sous forme de liste "
            "courte. Reste concret."
        )
    elif payload.kind == "intervention" and payload.field == "summary":
        rule = (
            "Rédige un compte rendu d'intervention technique : constat, actions réalisées, "
            "résultat et suites éventuelles. Reste factuel."
        )
    system = (
        "Tu es l'assistant rédactionnel de SI PILOT. Tu aides à préparer des textes "
        "professionnels pour la gestion informatique. Réponds uniquement avec le texte "
        "demandé, en français, sans commentaire ni bloc de code. "
        f"{rule} "
        f"{tone_rules.get(payload.tone, tone_rules['professional'])} "
        f"{length_rules.get(payload.length, length_rules['medium'])} "
        "Si un texte actuel est fourni, améliore-le sans changer les faits. "
        "N'invente jamais de nom, de date, de montant ou de référence."
    )
    context_parts = [
        f"Type de document : {kind_labels.get(payload.kind, payload.kind)}.",
        f"Champ à produire : {field_labels.get(payload.field, payload.field)}.",
    ]
    if payload.title and payload.title.strip():
        context_parts.append(f"Titre ou objet déjà saisi : {payload.title.strip()}.")
    if payload.current and payload.current.strip():
        context_parts.append(f"Texte actuel à améliorer :\n{payload.current.strip()}")
    if payload.context and payload.context.strip():
        context_parts.append(f"Contexte complémentaire :\n{payload.context.strip()}")
    if payload.instructions and payload.instructions.strip():
        context_parts.append(f"Consigne supplémentaire : {payload.instructions.strip()}")
    context_parts.append(
        "Produis uniquement le texte final, sans introduction ni explication."
    )
    started = time.perf_counter()
    try:
        answer, _usage = _complete(
            config,
            [
                {"role": "system", "content": system},
                {"role": "user", "content": "\n\n".join(context_parts)},
            ],
        )
    except Exception:
        _record_run(
            db,
            actor=actor,
            request_summary=f"Rédaction IA {payload.kind}/{payload.field}",
            include_context=False,
            status="error",
            duration_ms=round((time.perf_counter() - started) * 1000),
            feature_code="ai_compose",
            error_code="AI_ERROR",
        )
        raise
    clean = answer.strip()
    clean = re.sub(r"^```(?:markdown|text)?\s*", "", clean)
    clean = re.sub(r"\s*```$", "", clean).strip()
    duration = round((time.perf_counter() - started) * 1000)
    _record_run(
        db,
        actor=actor,
        request_summary=f"Rédaction IA {payload.kind}/{payload.field}",
        include_context=False,
        status="success",
        duration_ms=duration,
        feature_code="ai_compose",
        response_text=clean[:4000],
        http_status=200,
    )
    return AiComposeResponse(
        text=clean,
        kind=payload.kind,
        field=payload.field,
        duration_ms=duration,
    )


def chat(
    db: Session,
    messages: list[AiChatMessage],
    *,
    actor: User,
    include_context: bool | None = None,
    context: AiContext | None = None,
    request: Request | None = None,
) -> AiChatResponse:
    config = get_config(db)
    if not config.enabled:
        raise ValidationAppError("L'assistant IA est désactivé.")
    use_context = (
        config.include_fleet_context if include_context is None else include_context
    )
    summary = next(
        (message.content for message in messages if message.role == "user"),
        "Question assistant",
    )
    last_user_message = next(
        (
            message.content
            for message in reversed(messages)
            if message.role == "user"
        ),
        summary,
    )
    tool_results, tools_used = ai_tools_service.run_tools(
        db, actor, last_user_message
    )
    sources: list[dict[str, Any]] = []
    seen_sources: set[tuple[str, str]] = set()
    for result in tool_results:
        for source in result.get("sources", []):
            key = (str(source.get("kind")), str(source.get("id")))
            if key in seen_sources:
                continue
            seen_sources.add(key)
            sources.append(source)
    system_content = SYSTEM_PROMPT
    if use_context:
        system_content = f"{SYSTEM_PROMPT}\n\n{_fleet_context(db)}"
    context_text = _context_block(db, context, actor)
    if context_text:
        system_content = f"{system_content}\n\n{context_text}"
    if tool_results:
        system_content = (
            f"{system_content}\n\nRésultats d'outils (lecture seule, extraits) :\n"
            f"{ai_tools_service.format_tool_results(tool_results)}"
        )
    payload_messages: list[dict[str, str]] = [
        {"role": "system", "content": system_content}
    ]
    for message in messages[-12:]:
        payload_messages.append({"role": message.role, "content": message.content})
    started = time.perf_counter()
    try:
        answer, usage = _complete(config, payload_messages)
    except Exception as exc:
        duration = round((time.perf_counter() - started) * 1000)
        _record_run(
            db,
            actor=actor,
            request_summary=summary,
            include_context=use_context,
            status="error",
            duration_ms=duration,
            context=context,
            tools_used=tools_used,
            error_code=type(exc).__name__,
        )
        raise
    duration = round((time.perf_counter() - started) * 1000)
    clean_answer, actions = _extract_actions(answer)
    _record_run(
        db,
        actor=actor,
        request_summary=summary,
        include_context=use_context,
        status="success",
        duration_ms=duration,
        context=context,
        tools_used=tools_used,
        response_text=clean_answer,
        http_status=200,
    )
    return AiChatResponse(
        message=clean_answer,
        model=config.model,
        provider=config.provider,
        duration_ms=duration,
        usage=usage,
        tools_used=tools_used,
        suggestions=_suggestions(tools_used),
        actions=actions,
        sources=[AiSource.model_validate(source) for source in sources],
    )
