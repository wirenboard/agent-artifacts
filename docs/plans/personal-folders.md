# Personal folders

With files in Google Drive everything goes to one shared folder. A person
should be able to keep some work in a folder of their own, and choose where new
files go. Google still decides who opens a file. The mockup is approved; this
page holds the rules and the order of work.

## Rules

- A project or a file without a project lives in one of two places: the shared
  folder or the account's own folder. A project moves as a whole; its files
  cannot live apart from it.
- The own folder is in the person's My Drive. The service creates it on
  request, or the person gives a link to a folder they own. It cannot be the
  shared folder, a folder inside it or above it, or another account's folder.
- Sharing stays in Google Drive. The service never changes permissions.
- New files go to the account's default: shared, own, or ask. With "ask" an
  agent asks the person and may record the answer as the default. A request can
  always name the place. Without an own folder everything works as before.
- A move that lets more people in is confirmed first. A move to the own folder
  happens at once, with Undo. An agent moves only when the person asks.
- Links, versions and comments survive a move.
- Titles, comments and versions are shown only to people who can open the
  folder. They are in the service's database, so a server administrator can
  read them; the interface must not promise more.

## What changes in the code

- **Roots.** `drive_destination` stays the one pinned shared folder. An
  account's own folder and default place are stored with the account.
  `drive_folders` already has a root for each row; names become unique inside a
  root, and files without a project get one folder per root.
- **Access to names.** The project page, and the list of a project's files
  beside an open file, ask Google about the folder with the viewer's account.
  Access to one file is not access to its neighbours' titles.
- **Moving a project** changes the parent of its folder: one Drive request,
  recorded before it is sent and checked after, as renames and moves are now.
- **Moving a file** extends the existing move to folders of different roots.
  The check that both folders have the same permissions stays for moves inside
  the shared folder. Between roots the difference is the purpose, and in an own
  folder each project may be shared with other people.
- **Permissions given directly** to a file or a project folder stay with it when
  it moves. Look for them before a move to the own folder and tell the person.

## Order of work

1. Project names and file lists follow the viewer's access in Google Drive.
2. The own folder, the default place and the place of a new project or file, in
   the account and the API.
3. Moves between the places, in the account and the API.
4. The command line, the skill and the extension.

All four are done. Before the release, check with real Google accounts that a colleague loses
access after a move to the own folder and gets it back after the return.
Shared Drive as the shared folder comes later: moves there are not enabled yet.
