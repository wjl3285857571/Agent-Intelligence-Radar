"""Safe credential-management CLI operations."""

import argparse
import json

from .credentials import CredentialError, get_credential_store, parse_reference
from .redact import redact


def run_cred(args, store=None):
    store = store or get_credential_store()
    if args.cred_command == "ls":
        return json.dumps(redact(store.list()), ensure_ascii=False, indent=2)
    if args.cred_command == "status":
        platform, label = parse_reference(args.reference if args.reference.startswith("air.cred.")
                                          else "air.cred." + args.reference)
        return json.dumps(redact({"entry": "air.cred." + platform + (("." + label) if label else ""),
                                  "status": store.status(platform, label)}), ensure_ascii=False)
    if args.cred_command == "delete":
        platform, label = parse_reference(args.reference if args.reference.startswith("air.cred.")
                                          else "air.cred." + args.reference)
        removed = store.delete(platform, label)
        return json.dumps(redact({"status": store.status(platform, label), "deleted": removed}), ensure_ascii=False)
    if args.cred_command == "purge":
        platform, label = parse_reference(args.reference if args.reference.startswith("air.cred.")
                                          else "air.cred." + args.reference)
        if label:
            raise CredentialError("purge accepts a platform only")
        removed = store.purge(platform)
        return json.dumps(redact({"platform": platform, "deleted": removed}), ensure_ascii=False)
    raise CredentialError("unknown credential command")


def add_parser(subparsers):
    parser = subparsers.add_parser("cred")
    commands = parser.add_subparsers(dest="cred_command", required=True)
    commands.add_parser("ls")
    for name in ("status", "delete", "purge"):
        command = commands.add_parser(name)
        command.add_argument("reference")
