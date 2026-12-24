# pybbsterm: Terminal emulator for calling BBSs.

![The Quantum Wormhole screenshot](https://b.rvalles.net/unsorted/pybbsterm_tqw.png)

## Use cases (non-exhaustive)
* Explore terminal protocols.
* Connect to BBSs.

## Highlights
* `Python 3.10+` code.
* Built with `pygame-ce`.
* Targets `ANSI-BBS` compatibility.
  * Already has great compatibility with a range of BBSs.
* `cp437` translation.
* Multiple connectivity options.
  * `EndpointTCP` connects the terminal to a remote host:port.
    * Call internet-exposed BBSs.
  * `EndpointReplay` allows for playing stored logs.
    * Useful for debugging.
  * `EndpointSerial` attaches terminal to a serial port.
    * Null-modem direct connections.
    * Interface with modems, call remote computers.
    * Requires `pySerial`.
  * `EndpointSSH` for SSH2 connections.
    * Uses the system's libssh 0.10+.
* Terminal font is settable.
* Multiple color schemes.
* File transfers.
  * X/YMODEM and Kermit.
  * pybbsterm-xfer for file transfers w/o the terminal.
* Sixel graphics.
* BBS directory (addresses and logins).
* Easy to use.
* MIT License. See LICENSE file.

## Install
* Install with `pipx install pybbsterm`, or `pip install pybbsterm` in a venv.

## Usage
* Ensure `Python 3.10+`, `pygame-ce 2.5+`, `pySerial 3.1+` are installed.
* Command examples
  * Run `pybbsterm -h` for verbose usage help.
  * Run `pybbsterm -t 20forbeers.com:1337` to connect to 20forbeers.
  * Run `pybbsterm --scheme help` to list available color schemes.
  * Run `pybbsterm --save 20forbeers -t 20forbeers.com:1337` to add an entry to the directory.
  * Run `pybbsterm -b 20forbeers` to connect to that entry, `pybbsterm -l` to list them.
* Use of bitmap fonts is recommended.
  * `Open Type Bitmap` (`.otb`) fonts preferred
  * A good set is `oldschool-pc-fonts` found at: https://int10h.org
* Keyboard shortcuts
  * `Alt-x` will exit.
  * `Alt-v` to paste the clipboard.
  * `Alt-l` to auto-type stored login/password.
  * `Alt-s` for sending files.
  * `Alt-r` for receiving files.
  * `PrtScn` and `Shift-F12` will start/finish capture of incoming bytes into file.
  * `Control +/-` or `Control PgUp/PgDn` will integer-scale the output window.
  * `Shift-Esc` will close connection.
  * `Shift-F1` to `Shift-F4` with EndpointReplay to advance through the log.

## Caveats
* Encoding is always `cp437`.
* Directory stores login/password in plaintext (not encrypted).
* Tested primarily on Linux; written to work elsewhere, but less tested.

## Author
Roc Vallès Domènech
