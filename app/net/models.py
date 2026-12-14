"""Tables of the agent network (net_*). Existing SYSAI tables are not changed: links to them are plain foreign keys
that cascade or are cleared when the account, the person or the department goes away."""
from sqlalchemy import JSON, Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint, false
from sqlalchemy.orm import deferred

from ..db import Base, now


class NetAgent(Base):
    """One agent on one computer: opo-ivanov works for the account ivanov, from his PC, in his Hermes profile."""
    __tablename__ = "net_agents"
    id = Column(Integer, primary_key=True)
    name = Column(String(64), nullable=False, unique=True)            # also the name of the harness profile
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True)  # Telegram of notify_me
    department_id = Column(Integer, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True)
    harness = Column(String(20), default="hermes")                     # hermes | openclaw | other
    host = Column(String(120), default="")                             # the computer, as the installer reported it
    status = Column(String(12), default="pending")                     # pending | active | disabled
    versions = Column(JSON, nullable=True)                             # {"harness": "…", "sync": "…", "plc-kit": "…"}
    hub_state = Column(JSON, nullable=True)                            # {"skills"|"tools": {name: version}, "conflicts": [names]}
    last_seen_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=now)
    created_by = Column(String(64), default="")
    debug_until = Column(DateTime(timezone=True), nullable=True)       # the debug mode: full texts in the trace until then
    debug_by = Column(String(64), default="")
    update_rev = Column(Integer, default=0)                            # «обновить сейчас»: the pulse carries it, the PC updates at once


class NetAgentToken(Base):
    """Only hashes are kept: a one-time connect code (10 minutes) and the token of the agent it is exchanged for."""
    __tablename__ = "net_agent_tokens"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(10), nullable=False, default="agent")          # connect | agent
    token_hash = Column(String(64), nullable=False, unique=True)
    hint = Column(String(8), default="")                               # the last characters, to tell tokens apart
    created_at = Column(DateTime(timezone=True), default=now)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    used_from = Column(String(64), default="")
    revoked_at = Column(DateTime(timezone=True), nullable=True)


class NetAccessProfile(Base):
    """What an agent may do (sections of TASKS.md 2.2). Built-in templates and the company's own."""
    __tablename__ = "net_access_profiles"
    id = Column(Integer, primary_key=True)
    code = Column(String(40), nullable=False, unique=True)
    name = Column(String(120), nullable=False)
    description = Column(Text, default="")
    rules = Column(JSON, nullable=False)
    version = Column(Integer, nullable=False, default=1)
    builtin = Column(Boolean, default=False)
    updated_at = Column(DateTime(timezone=True), default=now)
    updated_by = Column(String(64), default="")
    # what of the defaults in the code this built-in profile was already given: {"mcp": [servers], "main": "mid"}.
    # A new default is given once; what a person took away afterwards is not brought back (access.ensure_builtin)
    given = Column(JSON, nullable=True)


class NetAgentAccess(Base):
    """The profile of one agent, its personal exceptions and what the computer has applied."""
    __tablename__ = "net_agent_access"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="CASCADE"), nullable=False, unique=True)
    profile_id = Column(Integer, ForeignKey("net_access_profiles.id", ondelete="SET NULL"), nullable=True)
    workspace_default = Column(Boolean, nullable=False, default=False, server_default=false())
    overrides = Column(JSON, nullable=True)
    applied_rev = Column(String(16), default="")
    applied_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=now)
    updated_by = Column(String(64), default="")


class NetSkill(Base):
    """An item of SYSAI_Hub — one hub for every agent of the network: a skill (SKILL.md: how to do it our way) or a
    tool (TOOL.md: an MCP server or a program the agent runs)."""
    __tablename__ = "net_skills"
    id = Column(Integer, primary_key=True)
    name = Column(String(64), nullable=False, unique=True)             # the folder name, like the SKILL.md name
    kind = Column(String(10), default="skill")                         # skill | mcp | program
    delivery = Column(String(10), default="always")                    # always: every allowed agent | on_demand: taken
    title = Column(String(200), default="")
    description = Column(Text, default="")
    department_id = Column(Integer, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True)  # owner department
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    audience = Column(JSON, nullable=True)                             # {"all": true} | {"departments": [ids]}
    status = Column(String(12), default="draft")                       # draft | review | published | retired
    current_version = Column(String(20), default="")                   # the published version agents get
    created_at = Column(DateTime(timezone=True), default=now)
    updated_at = Column(DateTime(timezone=True), default=now)


class NetSkillVersion(Base):
    """A version is never changed after publishing: a fix is a new version, a rollback picks an older one."""
    __tablename__ = "net_skill_versions"
    __table_args__ = (UniqueConstraint("skill_id", "version", name="uq_net_skill_version"),)
    id = Column(Integer, primary_key=True)
    skill_id = Column(Integer, ForeignKey("net_skills.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(String(20), nullable=False)
    blob = deferred(Column(LargeBinary, nullable=False))               # the skill folder as a zip (at most 2 MB)
    sha256 = Column(String(64), nullable=False)
    size = Column(Integer, default=0)
    files = Column(JSON, nullable=True)                                # [{"path", "size"}]
    skill_md = Column(Text, default="")                                # SKILL.md or TOOL.md of the version
    spec = Column(JSON, nullable=True)                                 # a tool: how to run it (TOOL.md frontmatter)
    changelog = Column(Text, default="")
    why = Column(Text, default="")                                     # the agent's explanation of a proposal
    checks = Column(JSON, nullable=True)                               # {"errors": [...], "warnings": [...]}
    status = Column(String(12), default="draft")                       # draft | review | published | rejected
    author_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    author_agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=now)
    decided_by = Column(String(64), default="")
    decided_at = Column(DateTime(timezone=True), nullable=True)
    decision_note = Column(Text, default="")


class NetHubPick(Base):
    """An item «on demand» the agent took itself (hub_take): the synchronizer installs it like the «always» ones."""
    __tablename__ = "net_hub_picks"
    __table_args__ = (UniqueConstraint("agent_id", "name", name="uq_net_hub_pick"),)
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(64), nullable=False)
    why = Column(String(300), default="")
    at = Column(DateTime(timezone=True), default=now)


class NetFile(Base):
    """A file or a folder of the shared storage. Sections: «Общее» and one per department; inside — any folders.
    A file keeps every version; the bytes are in the S3 storage of SYSAI (or on the disk when it is not set up)."""
    __tablename__ = "net_files"
    __table_args__ = (UniqueConstraint("path", name="uq_net_file_path"), Index("ix_net_files_folder", "folder"))
    id = Column(Integer, primary_key=True)
    path = Column(String(600), nullable=False)                         # «ОПО/24-017/IO.xlsx»: section/folders/name
    folder = Column(String(600), nullable=False, default="")           # «ОПО/24-017»
    name = Column(String(255), nullable=False)
    is_folder = Column(Boolean, default=False)
    size = Column(Integer, default=0)
    sha256 = Column(String(64), default="")
    mime = Column(String(120), default="")
    version = Column(Integer, default=0)                               # the current version (files)
    note = Column(String(500), default="")                             # what it is (the folder or the file)
    created_at = Column(DateTime(timezone=True), default=now)
    created_by = Column(String(64), default="")
    updated_at = Column(DateTime(timezone=True), default=now)
    updated_by = Column(String(64), default="")                        # a person (login) or an agent (its name)
    updated_by_agent = Column(Boolean, default=False)
    deleted_at = Column(DateTime(timezone=True), nullable=True)        # in the trash: hidden, the bytes kept
    deleted_by = Column(String(64), default="")


class NetFileVersion(Base):
    __tablename__ = "net_file_versions"
    __table_args__ = (UniqueConstraint("file_id", "version", name="uq_net_file_version"),)
    id = Column(Integer, primary_key=True)
    file_id = Column(Integer, ForeignKey("net_files.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    size = Column(Integer, default=0)
    sha256 = Column(String(64), nullable=False)
    mime = Column(String(120), default="")
    key = Column(String(300), nullable=False)                          # «s3:net/…» or «disk:net/…»
    note = Column(String(500), default="")                             # what changed
    at = Column(DateTime(timezone=True), default=now)
    by = Column(String(64), default="")
    by_agent = Column(Boolean, default=False)


class NetSkillUsage(Base):
    __tablename__ = "net_skill_usage"
    id = Column(Integer, primary_key=True)
    skill = Column(String(64), nullable=False, index=True)
    version = Column(String(20), default="")
    agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="CASCADE"), nullable=True, index=True)
    at = Column(DateTime(timezone=True), default=now)
    tokens = Column(Integer, default=0)
    ok = Column(Boolean, nullable=True)
    edits_after = Column(Integer, nullable=True)


class NetEvent(Base):
    """The journal: who (a person or an agent), what, over what, when, «было → стало»."""
    __tablename__ = "net_events"
    __table_args__ = (Index("ix_net_events_agent_at", "agent_id", "at"),)
    id = Column(Integer, primary_key=True)
    at = Column(DateTime(timezone=True), default=now, index=True)
    actor_kind = Column(String(8), default="user")                     # user | agent | system
    actor = Column(String(64), default="")
    agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="CASCADE"), nullable=True)
    action = Column(String(60), nullable=False)
    target = Column(String(160), default="")
    details = Column(JSON, nullable=True)


class NetSpend(Base):
    """One request of an agent through the gateway: what it cost, the project and the skill it was for, how long it
    took and how it ended (refused and failed requests too, at no cost) — the model part of the trace (ОПО-5.7)."""
    __tablename__ = "net_spend"
    __table_args__ = (Index("ix_net_spend_agent_day", "agent_id", "day"),)
    id = Column(Integer, primary_key=True)
    day = Column(String(10), nullable=False, index=True)               # YYYY-MM-DD, UTC
    at = Column(DateTime(timezone=True), default=now)
    agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="CASCADE"), nullable=True)
    user_id = Column(Integer, nullable=True)
    tier = Column(String(12), default="")
    model = Column(String(120), default="")
    project = Column(String(64), default="", index=True)
    skill = Column(String(64), default="")
    prompt_tokens = Column(Integer, default=0)
    completion_tokens = Column(Integer, default=0)
    cost = Column(Float, default=0.0)
    cached_tokens = Column(Integer, default=0)                         # of prompt_tokens, read from the prompt cache
    ms = Column(Integer, default=0)                                    # from the request to the last byte of the answer
    ok = Column(Boolean, default=True)
    error = Column(String(300), default="")                            # «code: message» of a refused or failed request
    role = Column(String(16), default="")                              # "" the main model | workers | compression | vision
    task = Column(String(64), default="")                              # X-SYSAI-Task: the task of the board
    route = Column(String(120), default="")                            # sysai/auto: «jev:low», «jev→mid: HTTP 503 …»
    # what the request was made of (trace.anatomy); the tokens of the parts are estimates by their characters
    n_msgs = Column(Integer, default=0)                                # messages of the conversation in the request
    n_tools = Column(Integer, default=0)                               # definitions of tools in the request
    tok_tools = Column(Integer, default=0)                             # … their tokens
    tok_system = Column(Integer, default=0)                            # the system prompt
    tok_history = Column(Integer, default=0)                           # the conversation: messages, results of tools
    tok_last_result = Column(Integer, default=0)                       # of it — the results the last step brought
    last_result_tool = Column(String(64), default="")                  # the tool of the biggest of them
    n_images = Column(Integer, default=0)
    turn = Column(Integer, default=0)                                  # which request of the conversation
    conv = Column(String(12), default="")                              # the conversation's mark (system + first message)


class NetDebug(Base):
    """Full texts of one step while the debug mode of the agent is on (24 hours), kept for 7 days: the end of the
    request and the answer of a model call, or the arguments and the result of an MCP call."""
    __tablename__ = "net_debug"
    __table_args__ = (Index("ix_net_debug_ref", "kind", "ref_id"),)
    id = Column(Integer, primary_key=True)
    at = Column(DateTime(timezone=True), default=now, index=True)
    agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(8), nullable=False)                           # model (net_spend.id) | mcp (net_events.id)
    ref_id = Column(Integer, nullable=False)
    request = Column(JSON, nullable=True)
    response = Column(JSON, nullable=True)


class NetMemory(Base):
    """The journal of the shared memory (Hindsight): every «remember» an agent sends goes here first, then to Hindsight.
    Nothing is lost when Hindsight is down, and recall answers from here until it is back."""
    __tablename__ = "net_memory"
    __table_args__ = (UniqueConstraint("bank", "digest", name="uq_net_memory_bank_digest"),
                      Index("ix_net_memory_bank_at", "bank", "at"))
    id = Column(Integer, primary_key=True)
    at = Column(DateTime(timezone=True), default=now)
    agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="SET NULL"), nullable=True)
    bank = Column(String(64), nullable=False)
    document_id = Column(String(200), default="")
    context = Column(String(300), default="")
    text = Column(Text, nullable=False)
    digest = Column(String(64), nullable=False)                        # sha256 of the text: a resent item is one row
    delivered = Column(Boolean, default=False)                         # Hindsight took it (2xx)
    delivered_at = Column(DateTime(timezone=True), nullable=True)


# ----------------------------------------------------------------------------- A2A: the agents of a department as a team
class NetA2APersona(Base):
    """The character of one agent in the team (docs/opo/A2A.md) and what the team needs to know of it now: is its
    window open, is its person at the computer, may it be lent at all."""
    __tablename__ = "net_a2a_persona"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="CASCADE"), nullable=False, unique=True)
    display = Column(String(40), default="")                           # «Ирина»: empty — from the person's name
    character = Column(String(300), default="")                        # one line of character, in its own words
    traits = Column(JSON, nullable=True)                               # {helpful, curious, careful, social, stamina} 0..1
    lend = Column(Boolean, default=True)                               # the person lets the agent help others
    polled_at = Column(DateTime(timezone=True), nullable=True)         # the window asked the last time (open = fresh)
    ready = Column(Boolean, default=False)                             # Hermes of the window is ready
    own_busy = Column(Boolean, default=False)                          # working on its person's task right now
    owner_seen_at = Column(DateTime(timezone=True), nullable=True)     # the person wrote to it the last time
    claim_seq = Column(Integer, default=0, nullable=False)             # compare-and-set: one team takes the agent
    updated_at = Column(DateTime(timezone=True), default=now)
    updated_by = Column(String(64), default="")


class NetA2AMission(Base):
    """One heavy task the team works on. The root member is its leader."""
    __tablename__ = "net_a2a_missions"
    id = Column(Integer, primary_key=True)
    title = Column(String(200), nullable=False)
    goal = Column(Text, default="")
    department_id = Column(Integer, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True)
    origin_agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(12), default="open")                        # open | done | stopped
    summary = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=now)
    closed_at = Column(DateTime(timezone=True), nullable=True)
    closed_by = Column(String(64), default="")


class NetA2AMember(Base):
    """An agent in a mission; `parent_id` — the member who called it (the tree)."""
    __tablename__ = "net_a2a_members"
    __table_args__ = (Index("ix_net_a2a_members_agent_state", "agent_id", "state"),)
    id = Column(Integer, primary_key=True)
    mission_id = Column(Integer, ForeignKey("net_a2a_missions.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="CASCADE"), nullable=False)
    parent_id = Column(Integer, ForeignKey("net_a2a_members.id", ondelete="SET NULL"), nullable=True)
    # leader (the root) | approval (waits for the superuser) | invited | working | left | declined | recalled | released
    state = Column(String(12), default="invited")
    why = Column(String(300), default="")                              # what it said joining, declining or leaving
    will = Column(Float, default=0.0)                                  # the willingness it decided with
    swarm = Column(Boolean, default=False)                             # it runs its swarm for the mission
    doing = Column(String(300), default="")                            # the last line of its work (the log)
    status_asked_at = Column(DateTime(timezone=True), nullable=True)   # the leader asked for a status, not yet given
    joined_at = Column(DateTime(timezone=True), default=now)
    left_at = Column(DateTime(timezone=True), nullable=True)


class NetA2ATask(Base):
    """A task a leader gave to a member of its branch."""
    __tablename__ = "net_a2a_tasks"
    id = Column(Integer, primary_key=True)
    mission_id = Column(Integer, ForeignKey("net_a2a_missions.id", ondelete="CASCADE"), nullable=False, index=True)
    member_id = Column(Integer, ForeignKey("net_a2a_members.id", ondelete="CASCADE"), nullable=False, index=True)
    by_member_id = Column(Integer, ForeignKey("net_a2a_members.id", ondelete="SET NULL"), nullable=True)
    title = Column(String(200), nullable=False)
    details = Column(Text, default="")
    state = Column(String(10), default="todo")                         # todo | work | done | blocked
    result = Column(Text, default="")
    handed_from = Column(String(64), default="")                       # the agent it came from when that one was recalled
    seen = Column(Boolean, default=False)                              # the member's session got it
    created_at = Column(DateTime(timezone=True), default=now)
    updated_at = Column(DateTime(timezone=True), default=now)


class NetA2AEvent(Base):
    """The shared journal of a mission: who came, who said what, who gave what to whom. Notes are the mission's shared
    memory (and go to the company bank too)."""
    __tablename__ = "net_a2a_events"
    id = Column(Integer, primary_key=True)
    mission_id = Column(Integer, ForeignKey("net_a2a_missions.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(Integer, ForeignKey("net_agents.id", ondelete="SET NULL"), nullable=True)
    kind = Column(String(16), nullable=False)
    text = Column(Text, default="")
    data = Column(JSON, nullable=True)
    at = Column(DateTime(timezone=True), default=now, index=True)
