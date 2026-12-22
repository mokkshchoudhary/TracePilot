import argparse
import sys
import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from tracepilot_api.db import make_session_factory
from tracepilot_api.models import ApiKey, Organization, Project
from tracepilot_api.security import issue_key


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tracepilot-admin")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-project")
    create.add_argument("--name", required=True)
    create.add_argument("--scopes", default="traces:write,traces:read")
    key = sub.add_parser("create-key")
    key.add_argument("--project-id", required=True)
    key.add_argument("--scopes", default="traces:write,traces:read")
    revoke = sub.add_parser("revoke-key")
    revoke.add_argument("--key-id", required=True)
    listing = sub.add_parser("list-keys")
    listing.add_argument("--project-id", required=True)
    sub.add_parser("list-projects")
    args = parser.parse_args(argv)
    Session = make_session_factory()
    with Session() as db:
        if args.command == "create-project":
            org = db.scalar(
                select(Organization)
                .where(Organization.name == "Local organization")
                .order_by(Organization.created_at)
            )
            if org is None:
                org = Organization(name="Local organization")
                db.add(org)
                db.flush()
            scopes = _parse_scopes(parser, args.scopes)
            project = Project(name=args.name, organization_id=org.id)
            db.add(project)
            db.flush()
            raw, digest = issue_key()
            api_key = ApiKey(project_id=project.id, key_digest=digest, scopes=scopes)
            db.add(api_key)
            db.commit()
            print(
                f"project_id: {project.id}\nkey_id: {api_key.id}\nproject_key: {raw}\n"
                "Store this key now; it will not be shown again."
            )
        elif args.command == "create-key":
            try:
                project_id = uuid.UUID(args.project_id)
            except ValueError:
                parser.error("Invalid project ID")
            if db.get(Project, project_id) is None:
                parser.error("Project not found")
            scopes = _parse_scopes(parser, args.scopes)
            raw, digest = issue_key()
            api_key = ApiKey(project_id=project_id, key_digest=digest, scopes=scopes)
            db.add(api_key)
            db.commit()
            print(
                f"key_id: {api_key.id}\nproject_key: {raw}\n"
                "Store this key now; it will not be shown again."
            )
        elif args.command == "revoke-key":
            try:
                key_id = uuid.UUID(args.key_id)
            except ValueError:
                parser.error("Invalid key ID")
            item = db.get(ApiKey, key_id)
            if item is None:
                parser.error("Key not found")
            item.revoked_at = datetime.now(UTC)
            db.commit()
            print(f"Revoked key {item.id}.")
        elif args.command == "list-keys":
            try:
                project_id = uuid.UUID(args.project_id)
            except ValueError:
                parser.error("Invalid project ID")
            for item in db.scalars(
                select(ApiKey).where(ApiKey.project_id == project_id).order_by(ApiKey.created_at)
            ):
                print(
                    f"{item.id} {item.created_at.isoformat()} revoked={item.revoked_at is not None}"
                )
        else:
            for project in db.scalars(select(Project).order_by(Project.created_at)):
                print(f"{project.id} {project.name} {project.created_at.isoformat()}")
    return 0


def _parse_scopes(parser, raw):
    allowed = {"traces:write", "traces:read", "prompts:read", "evaluations:run"}
    scopes = list(dict.fromkeys(x.strip() for x in raw.split(",") if x.strip()))
    if not scopes or set(scopes) - allowed:
        parser.error("Scopes must be a comma-separated list of: " + ", ".join(sorted(allowed)))
    return scopes


if __name__ == "__main__":
    sys.exit(main())
