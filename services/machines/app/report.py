"""What a machine says about itself (cli/src/machine.rs). Everything is optional, unknown fields are
dropped and sizes are bounded: a report is shown to the owner, but written by another computer."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Text = Annotated[str, Field(max_length=120)]
Number = Annotated[float, Field(ge=-1e15, le=1e18, allow_inf_nan=False)]


class Part(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Cpu(Part):
    name: Text = ""
    cores: Number | None = None
    load: Number | None = None
    load1: Number | None = None
    temp: Number | None = None


class Gpu(Part):
    name: Text = ""
    load: Number | None = None
    temp: Number | None = None
    watts: Number | None = None
    used: Number | None = None
    total: Number | None = None


class Memory(Part):
    used: Number = 0
    total: Number = 0


class Disk(Part):
    name: Text = ""
    mount: Text = ""
    used: Number = 0
    total: Number = 0


class Network(Part):
    interface: Text = ""
    ip: Text = ""
    tailscale: Text = ""
    down: Number | None = None
    up: Number | None = None


class Battery(Part):
    level: Number = 0
    charging: bool = False


class Process(Part):
    name: Text = ""
    count: Number = 1
    cpu: Number = 0
    memory: Number = 0


class Mode(Part):
    name: Literal["local", "remote"]
    user: Text = ""
    since: Number | None = None


class Use(Part):
    screen: Text = ""  # who's logged in at the screen
    login_screen: bool = False
    ssh: list[Text] = Field(default=[], max_length=50)  # where each open connection comes from
    streaming: bool = False


class Report(Part):
    hostname: Text = ""
    os: Text = ""
    kind: Literal["computer", "laptop", "server"] = "computer"
    version: Text = ""
    booted: Number | None = None
    cpu: Cpu | None = None
    gpu: Gpu | None = None
    memory: Memory | None = None
    disks: list[Disk] = Field(default=[], max_length=30)
    network: Network | None = None
    battery: Battery | None = None
    undervoltage: bool | None = None
    processes: list[Process] = Field(default=[], max_length=20)
    mode: Mode | None = None
    use: Use | None = None


class Bye(Part):
    reason: Literal["off", "restart", "sleep"]
