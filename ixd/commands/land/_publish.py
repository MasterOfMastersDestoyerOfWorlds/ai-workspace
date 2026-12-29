"""Publish the integration commits after a successful local landing and DONE transition."""

import os
import shlex
import subprocess

from ... import worktree


def push_remote(repo, branch):
    """Follow Git's push remote precedence, refusing ambiguous or local destinations."""
    remotes = worktree.git(repo, "remote").splitlines()
    for key in (f"branch.{branch}.pushRemote", "remote.pushDefault", f"branch.{branch}.remote"):
        remote = worktree.git(repo, "config", "--get", key, check=False)
        if remote:
            if remote not in remotes:
                raise ValueError(f"{key} does not name a configured remote")
            return remote
    if "origin" in remotes:
        return "origin"
    if len(remotes) == 1:
        return remotes[0]
    raise ValueError("no unambiguous push remote")


def publish(checkouts):
    """Try every repository, then fail once with a retry for each unpublished tip."""
    failures = []
    for repo, branch, commit in checkouts:
        ref = f"refs/heads/{branch}"
        label = f"{repo.name} {branch} {commit}"
        try:
            remote = push_remote(repo, branch)
        except ValueError as error:
            remote = None
            reason = str(error)
        # Pin the source so a retry cannot include newer commits. Never inherit a mirror push.
        command = [
            "git",
            "-C",
            str(repo),
            "-c",
            f"remote.{remote or 'REMOTE'}.mirror=false",
            "push",
            "--no-follow-tags",
            "--recurse-submodules=no",
            "--",
            remote or "REMOTE",
            f"{commit}:{ref}",
        ]
        if not remote:
            failures.append(
                f"{label}: {reason}. Replace REMOTE with a configured remote in {shlex.join(command)}"
            )
            continue
        print(f"== push {label} to {remote}/{branch}", flush=True)
        result = subprocess.run(command, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if result.returncode:
            failures.append(f"{label} to {remote}/{branch} failed. Retry with {shlex.join(command)}")
        else:
            print(f"== pushed {label} to {remote}/{branch}")
    if failures:
        raise SystemExit("Local landing and DONE succeeded. Do not land again.\n" + "\n".join(failures))
