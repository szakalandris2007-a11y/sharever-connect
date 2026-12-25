"""A key store in memory for DeviceSession's tests: the same methods as device_store.CredentialStore."""
from sharever_connect.device_store import BEFORE, OLD, CredentialBusyError, CredentialStorageError


class FakeKeys:
    credential = None
    fail_writes = False     # nothing can be written or removed
    fail_reads = 0          # how many more looks at the key fail
    held = ()               # the names put aside that another program holds

    def load(self):
        if self.fail_reads:
            self.fail_reads -= 1
            raise CredentialStorageError
        return self.credential

    def save(self, credential, *, keep=""):
        if self.fail_writes:
            raise CredentialStorageError
        if keep and self.credential is not None:
            self.aside()[keep] = self.credential
        self.credential = credential

    def aside(self):
        """The keys put aside, by name."""
        return vars(self).setdefault("_aside", {})

    def can_save(self):
        return not self.fail_writes

    def clear(self, *, old=False):
        gone = self.forget(BEFORE) and (not old or self.forget(OLD))
        self.save(None)
        if not gone:
            raise CredentialStorageError

    def kept(self, word):
        if word in self.held:
            raise CredentialBusyError
        return self.aside().get(word)

    def forget(self, word):
        if word in self.held:
            return False
        self.aside().pop(word, None)
        return True
