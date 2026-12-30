"""The games on the LAN page. A game may say it works only once it was really played over the shared LAN: ``tested``
is the day of that try. Without one its card says "Not tested yet"."""

from dataclasses import dataclass

HOST, FRIENDS = "Host", "Friends"


@dataclass(frozen=True)
class Step:
    who: str
    text: str


@dataclass(frozen=True)
class Game:
    key: str
    name: str
    steps: tuple
    tested: str = ""     # "30 Dec 2026"
    port: int = 0        # what goes after the host's address when the game asks for it; 0: the game says it itself

    def address(self, host):
        return f"{host}:{self.port}" if host and self.port else host


GAMES = (
    Game("minecraft", "Minecraft Java", (
        Step(HOST, "Open your world. Press Esc, then Open to LAN."),
        Step(FRIENDS, "Open Multiplayer. The world shows up by itself."),
        Step(FRIENDS, "Not there? Direct Connection: the address, a colon, and the port the host’s chat shows."),
    ), tested="30 Dec 2026"),
    Game("zomboid", "Project Zomboid", (
        Step(HOST, "Choose Host and start your server."),
        Step(FRIENDS, "Choose Join and paste the address."),
        Step(FRIENDS, "Pick a name and a password, then join."),
    )),
    Game("factorio", "Factorio", (
        Step(HOST, "Choose Multiplayer, then Host saved game."),
        Step(FRIENDS, "Choose Multiplayer, then Connect to address."),
        Step(FRIENDS, "Paste the address and connect."),
    )),
    Game("terraria", "Terraria", (
        Step(HOST, "Choose Multiplayer, then Host & Play."),
        Step(FRIENDS, "Choose Multiplayer, then Join via IP."),
        Step(FRIENDS, "Paste the address. Keep port 7777."),
    )),
    Game("rv", "RV There Yet?", (
        Step(HOST, "Host a game."),
        Step(FRIENDS, "Choose to join by IP."),
        Step(FRIENDS, "Paste the address and join."),
    )),
)

OTHER = Game("other", "Another game", (
    Step(HOST, "Host a LAN or direct IP game."),
    Step(FRIENDS, "Look in the game’s LAN list first."),
    Step(FRIENDS, "Not there? Join by IP and paste the address."),
))
