"""Opt-in route for a room. Only Hermes selects or refreshes credentials."""
from . import edi_live


class LiveRoute:
    def __init__(self):
        self.entry_id = None
        self.principal = None
        self.rotations = 0
        self.reselect = False

    @staticmethod
    def _identity(entry):
        if (not entry or entry.provider != 'openai-codex' or entry.auth_type != 'oauth'
                or (entry.runtime_base_url or edi_live.CODEX_BASE).rstrip('/') != edi_live.CODEX_BASE):
            raise edi_live.Refused('no_eligible_live_login')
        principal = edi_live._principal(entry.runtime_api_key)
        if not principal:
            raise edi_live.Refused('unknown_live_identity')
        return principal

    def credential(self):
        from agent.credential_pool import load_pool
        from speech.voice import live
        pool = load_pool('openai-codex')
        model = live.CHATGPT_LIVE_MODEL
        # Network reconnects reclaim the existing seat, not the next round-robin slot.
        if self.entry_id and self.reselect:
            # A repeated 404 during the offer is not quota exhaustion. Ask the
            # configured selector again, without marking any account unavailable.
            self.reselect=False
            entry=pool.select(model=model,endpoint_url=edi_live.CODEX_BASE)
            new=self._identity(entry)
            if new!=self.principal:
                self.rotations+=1
            self.entry_id,self.principal=entry.id,new
        elif self.entry_id:
            entry = pool.reclaim(self.entry_id, model=model)
        else:
            # Prefer the working Live sign-in only if Hermes can reclaim it for this model.
            primary = live._chatgpt_sign_in(read_only=True)
            entry = None
            if primary and (primary.base_url or '').rstrip('/') == edi_live.CODEX_BASE:
                selected = pool.entry_id_for_api_key(primary.bearer)
                if selected:
                    entry = pool.reclaim(selected, model=model)
            if not entry:
                entry = pool.select(model=model, endpoint_url=edi_live.CODEX_BASE)
        principal = self._identity(entry)
        if self.principal and self.principal != principal:
            raise edi_live.Refused('live_identity_changed')
        self.entry_id, self.principal = entry.id, principal
        return live.LiveCredential(entry.runtime_api_key, edi_live.CODEX_BASE,
                                   live.live_auth.KIND_SUBSCRIPTION, live.SOURCE_CHATGPT)

    def limited(self, retry_at):
        """Return a retry epoch, 0 for a new seat, or None for no safe retry."""
        from agent.credential_pool import load_pool
        from speech.voice import live
        if not self.entry_id:
            return None
        pool = load_pool('openai-codex')
        model = live.CHATGPT_LIVE_MODEL
        # The signal is about Live, not evidence that text models are exhausted.
        entry = pool.mark_exhausted_and_rotate(
            credential_id=self.entry_id, status_code=429, model=model,
            failure_reason='usage_window', error_context={'reason':'rate_limit_exceeded',
                                                         'reset_at':retry_at})
        if not entry:
            return retry_at or pool.next_available_at(model=model, endpoint_url=edi_live.CODEX_BASE)
        principal = self._identity(entry)
        if entry.id == self.entry_id or principal == self.principal:
            return retry_at
        self.entry_id, self.principal = entry.id, principal
        self.rotations += 1
        return 0
