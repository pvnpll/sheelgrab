# sheelgrab

This repository contains two independently installed projects.

| Project | Purpose | Setup |
| --- | --- | --- |
| [sheelgrab skill](skills/sheelgrab/) | Prepare videos or selected time ranges for your AI assistant | [Skill instructions](skills/sheelgrab/README.md) |
| [Instagram DM bot](instabot/) | Reply to eligible Instagram DMs with temporary MP4 links | [Google Cloud deployment](instabot/README.md) |

## Install the skill

```sh
npx skills add pvnpll/sheelgrab
```

The installer discovers the single skill in `skills/sheelgrab/`. For manual installation from a repository checkout or GitHub source archive, copy only that subfolder into your agent's skills directory. Run the [runtime setup](skills/sheelgrab/README.md#set-up-the-runtime) from the installed skill folder. Existing standalone installs can stay in place.

## Deploy the bot

Work from `instabot/`. The bot has its own requirements, Docker build context, deployment scripts, tests and pinned reader copy. It does not load the installed skill. Bot updates and deployments do not require reinstalling the skill.

## Development

Use separate virtual environments. Run each suite from its own directory.

```sh
(cd skills/sheelgrab && python3 -m unittest discover -s tests)
(cd instabot && python3 -m unittest)
```

To build a skill-only ZIP from a Git checkout, run

```sh
git archive --format=zip --prefix=sheelgrab/ -o sheelgrab.zip HEAD:skills/sheelgrab
```
