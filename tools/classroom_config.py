"""Generate an operator-owned classroom credential file, never print tokens."""
import argparse
import json
import os
from pathlib import Path
import secrets


_READABLE_ALPHABET = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'


def _readable_token(prefix):
    part1 = ''.join(secrets.choice(_READABLE_ALPHABET) for _ in range(4))
    part2 = ''.join(secrets.choice(_READABLE_ALPHABET) for _ in range(4))
    return f'{prefix}-{part1}-{part2}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--class-id', required=True)
    parser.add_argument('--students', required=True, nargs='+', help='Unique student aliases')
    parser.add_argument('--long', action='store_true', help='Generate 43-char high-entropy URL-safe tokens instead of short readable codes')
    args = parser.parse_args()
    if not args.class_id.strip() or len(set(args.students)) != len(args.students) or any(not s.strip() for s in args.students):
        parser.error('class and student aliases must be nonempty and unique')
    root = Path(__file__).resolve().parents[1]
    output = args.output.resolve()
    if output == root or root in output.parents:
        parser.error('credential file must be outside the repository')
    make_teacher = (lambda: secrets.token_urlsafe(32)) if args.long else (lambda: _readable_token('T'))
    make_student = (lambda: secrets.token_urlsafe(32)) if args.long else (lambda: _readable_token('S'))
    config = {'classes': {args.class_id: {'teacher_token': make_teacher(), 'students': {s: make_student() for s in args.students}}}}
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(config, stream, ensure_ascii=False, indent=2)
    print('Credential file created. Restrict its Windows ACL to the operator account; distribute each credential privately.')


if __name__ == '__main__':
    main()
