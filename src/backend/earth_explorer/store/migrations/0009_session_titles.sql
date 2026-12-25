-- Commands that only open a view, such as /library, no longer name a session, and paths in the home folder start
-- with ~. The index of the sessions is made again from their logs: the app reads every log at its start
-- (SessionStore.catch_up), and the logs themselves don't change.
DELETE FROM session_asset_events;
DELETE FROM sessions;
