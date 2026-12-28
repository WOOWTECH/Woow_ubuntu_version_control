#!/usr/bin/env python3
"""Minimal MQTT 3.1.1 client (Python stdlib only) for the update-path CI run.

CI only: it runs on a throwaway GitHub-hosted runner against the EMQX broker the run installed there.

  probe           connect/CONNACK/disconnect in a loop, one JSON line per attempt (downtime measurement)
  badprobe        logins that must be refused, in a loop: the right user with a wrong password, no credentials at
                  all, an unknown user; one JSON line per attempt (result accepted, refused or error). The wrong
                  password is generated once by the job (--wrong-password-file, masked and scrubbed like the other
                  generated values): a broker that logs a failed login's password (EMQX 5.8.9 while it stops)
                  must not put a value into a public log that the job cannot mask
  steady          one long-lived connection with PINGREQ; JSON lines for connected/disconnected events
  retain-set      publish a retained QoS 1 message
  retain-get      subscribe with a new clean session and report the retained message
  session-create  connect with clean session off, subscribe QoS 1, disconnect (the broker keeps the session)
  session-publish publish one QoS 1 message from another client
  session-check   reconnect with clean session off: session-present flag and the queued messages

The passwords are read from files (mode 0600, never printed). Results go to stdout as one JSON object (or to --out).
"""
import argparse
import hashlib
import json
import os
import secrets
import socket
import struct
import sys
import time

CONNECT, CONNACK, PUBLISH, PUBACK, SUBSCRIBE, SUBACK = 1, 2, 3, 4, 8, 9
PINGREQ, PINGRESP, DISCONNECT = 12, 13, 14


class MqttError(Exception):
    pass


def enc_len(n):
    """MQTT variable-length 'remaining length'."""
    if n < 0 or n > 268435455:
        raise ValueError('remaining length out of range')
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def dec_len(data):
    """(value, bytes used) of a remaining length at the start of data."""
    value, mult = 0, 1
    for i, byte in enumerate(data[:4]):
        value += (byte & 0x7F) * mult
        if not byte & 0x80:
            return value, i + 1
        mult *= 128
    raise MqttError('malformed remaining length')


def enc_str(data):
    if isinstance(data, str):
        data = data.encode('utf-8')
    return struct.pack('!H', len(data)) + data


def packet(ptype, flags=0, body=b''):
    return bytes([(ptype << 4) | flags]) + enc_len(len(body)) + body


def connect_packet(client_id, user=None, password=None, clean=True, keepalive=30):
    flags = (0x02 if clean else 0) | (0x80 if user is not None else 0) | (0x40 if password is not None else 0)
    body = enc_str('MQTT') + bytes([4, flags]) + struct.pack('!H', keepalive) + enc_str(client_id)
    if user is not None:
        body += enc_str(user)
    if password is not None:
        body += enc_str(password)
    return packet(CONNECT, 0, body)


def publish_packet(topic, payload, qos=0, retain=False, packet_id=1):
    body = enc_str(topic) + (struct.pack('!H', packet_id) if qos else b'') + payload
    return packet(PUBLISH, (qos << 1) | (1 if retain else 0), body)


def subscribe_packet(packet_id, topic, qos=1):
    return packet(SUBSCRIBE, 0x02, struct.pack('!H', packet_id) + enc_str(topic) + bytes([qos]))


def parse_connack(body):
    """(session_present, return_code)."""
    if len(body) != 2:
        raise MqttError('malformed CONNACK')
    return bool(body[0] & 0x01), body[1]


def parse_publish(flags, body):
    """(topic, qos, retain, packet_id, payload)."""
    qos, retain = (flags >> 1) & 0x03, bool(flags & 0x01)
    (tlen,) = struct.unpack('!H', body[:2])
    topic = body[2:2 + tlen].decode('utf-8')
    rest = body[2 + tlen:]
    packet_id = None
    if qos:
        (packet_id,) = struct.unpack('!H', rest[:2])
        rest = rest[2:]
    return topic, qos, retain, packet_id, rest


class Conn:
    def __init__(self, host, port, timeout=2.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.buf = b''

    def send(self, data):
        self.sock.sendall(data)

    def _fill(self, need, deadline):
        while len(self.buf) < need:
            left = deadline - time.monotonic()
            if left <= 0:
                raise socket.timeout('read timed out')
            self.sock.settimeout(left)
            chunk = self.sock.recv(65536)
            if not chunk:
                raise MqttError('connection closed by the broker')
            self.buf += chunk

    def read_packet(self, timeout):
        """(type, flags, body) of the next packet; socket.timeout when none arrives in time."""
        deadline = time.monotonic() + timeout
        self._fill(2, deadline)
        while True:
            try:
                length, used = dec_len(self.buf[1:])
                break
            except MqttError:
                if len(self.buf) >= 5:
                    raise
                self._fill(len(self.buf) + 1, deadline)
        total = 1 + used + length
        self._fill(total, deadline)
        header, body = self.buf[0], self.buf[1 + used:total]
        self.buf = self.buf[total:]
        return header >> 4, header & 0x0F, body

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def read_secret(path):
    with open(path, encoding='utf-8') as handle:
        return handle.read().strip('\r\n')


def open_session(args, client_id, clean, keepalive=30):
    """Connected Conn and the CONNACK session-present flag; raises on refusal."""
    conn = Conn(args.host, args.port, args.timeout)
    try:
        conn.send(connect_packet(client_id, args.user, read_secret(args.password_file), clean, keepalive))
        ptype, _, body = conn.read_packet(args.timeout)
        if ptype != CONNACK:
            raise MqttError(f'expected CONNACK, got packet type {ptype}')
        present, code = parse_connack(body)
        if code != 0:
            raise MqttError(f'CONNACK return code {code}')
        return conn, present
    except BaseException:
        conn.close()
        raise


def wait_for(conn, ptype, timeout, on_publish=None):
    """Read until a packet of ptype arrives; PUBLISH packets met on the way go to on_publish."""
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise MqttError(f'no packet of type {ptype} within {timeout}s')
        got, flags, body = conn.read_packet(left)
        if got == ptype:
            return flags, body
        if got == PUBLISH and on_publish is not None:
            on_publish(conn, flags, body)


def ack_publish(conn, flags, body, sink):
    topic, qos, retain, packet_id, payload = parse_publish(flags, body)
    sink.append({'topic': topic, 'qos': qos, 'retain': retain, 'payload': payload.decode('utf-8', 'replace'),
                 'sha256': hashlib.sha256(payload).hexdigest()})
    if qos == 1:
        conn.send(packet(PUBACK, 0, struct.pack('!H', packet_id)))


def drain(conn, sink, idle, total):
    """Collect PUBLISH packets until none arrived for `idle` seconds or `total` seconds passed."""
    end = time.monotonic() + total
    while time.monotonic() < end:
        try:
            ptype, flags, body = conn.read_packet(min(idle, max(0.05, end - time.monotonic())))
        except socket.timeout:
            return
        if ptype == PUBLISH:
            ack_publish(conn, flags, body, sink)


def emit(obj):
    print(json.dumps(obj, sort_keys=True))
    sys.stdout.flush()


def stopped(args):
    return bool(args.stop_file) and os.path.exists(args.stop_file)


def cmd_probe(args):
    password = read_secret(args.password_file)
    n = 0
    with open(args.out, 'a', encoding='utf-8', buffering=1) as out:
        while not stopped(args):
            started, ok, err = time.time(), False, ''
            try:
                conn = Conn(args.host, args.port, args.timeout)
                try:
                    conn.send(connect_packet(f'woow-ci-probe-{os.getpid()}-{n}', args.user, password, True, 10))
                    ptype, _, body = conn.read_packet(args.timeout)
                    if ptype == CONNACK and parse_connack(body)[1] == 0:
                        ok = True
                        conn.send(packet(DISCONNECT))
                    else:
                        err = f'unexpected answer type {ptype} {body.hex()}'
                finally:
                    conn.close()
            except (OSError, MqttError, ValueError) as error:
                err = f'{type(error).__name__}: {str(error)[:120]}'
            out.write(json.dumps({'t': round(started, 3), 'ok': ok, 'ms': round((time.time() - started) * 1000),
                                  'err': err}) + '\n')
            n += 1
            time.sleep(max(0.0, args.interval - (time.time() - started)))
    return 0


BAD_KINDS = ('wrong-password', 'anonymous', 'unknown-user')


MIN_WRONG_LEN = 16  # the job's generated wrong password (24 characters); scrub.py masks values of 6 or more


def check_wrong_password(wrong, real):
    """The job's wrong password: long enough to be masked and scrubbed, and never the real one."""
    if len(wrong) < MIN_WRONG_LEN:
        raise ValueError(f'the wrong password must have at least {MIN_WRONG_LEN} characters')
    if wrong == real:
        raise ValueError('the wrong password is the real one')
    return wrong


def bad_credentials(kind, user, wrong):
    """(user, password) of one bad login: the job's wrong password (masked and scrubbed), never a value made here."""
    if kind == 'anonymous':
        return None, None
    if kind == 'unknown-user':
        return f'woow-ci-nobody-{secrets.token_hex(4)}', wrong
    return user, wrong


def cmd_badprobe(args):
    """Logins that the broker must refuse; an accepted one is recorded as such (and disconnected at once)."""
    real = read_secret(args.password_file)
    wrong = check_wrong_password(read_secret(args.wrong_password_file), real)
    n = 0
    with open(args.out, 'a', encoding='utf-8', buffering=1) as out:
        while not stopped(args):
            kind = BAD_KINDS[n % len(BAD_KINDS)]
            user, password = bad_credentials(kind, args.user, wrong)
            started, result, code, err = time.time(), 'error', None, ''
            try:
                conn = Conn(args.host, args.port, args.timeout)
                try:
                    conn.send(connect_packet(f'woow-ci-bad-{os.getpid()}-{n}', user, password, True, 10))
                    ptype, _, body = conn.read_packet(args.timeout)
                    if ptype == CONNACK:
                        code = parse_connack(body)[1]
                        result = 'accepted' if code == 0 else 'refused'
                        if code == 0:
                            conn.send(packet(DISCONNECT))
                    else:
                        err = f'unexpected answer type {ptype}'
                finally:
                    conn.close()
            except (OSError, MqttError, ValueError) as error:
                err = f'{type(error).__name__}: {str(error)[:120]}'
            out.write(json.dumps({'t': round(started, 3), 'kind': kind, 'result': result, 'code': code,
                                  'ms': round((time.time() - started) * 1000), 'err': err}) + '\n')
            n += 1
            time.sleep(max(0.0, args.interval - (time.time() - started)))
    return 0


def cmd_steady(args):
    """A client that stays connected (like a real device); records when it loses and regains the broker."""
    with open(args.out, 'a', encoding='utf-8', buffering=1) as out:
        def event(name, detail=''):
            out.write(json.dumps({'t': round(time.time(), 3), 'event': name, 'detail': detail}) + '\n')

        up = False
        while not stopped(args):
            try:
                conn, _ = open_session(args, args.client_id, True, keepalive=15)
            except (OSError, MqttError, ValueError) as error:
                if up:
                    event('disconnected', f'{type(error).__name__}')
                    up = False
                time.sleep(args.interval)
                continue
            event('connected')
            up = True
            try:
                while not stopped(args):
                    conn.send(packet(PINGREQ))
                    wait_for(conn, PINGRESP, 3.0, on_publish=lambda c, f, b: None)
                    time.sleep(1.0)
            except (OSError, MqttError, ValueError) as error:
                event('disconnected', f'{type(error).__name__}: {str(error)[:80]}')
                up = False
            finally:
                conn.close()
        if up:
            event('stopped')
    return 0


def cmd_retain_set(args):
    payload = args.payload.encode('utf-8')
    conn, _ = open_session(args, f'woow-ci-retain-set-{os.getpid()}', True)
    try:
        conn.send(publish_packet(args.topic, payload, qos=1, retain=True, packet_id=1))
        wait_for(conn, PUBACK, args.timeout)
        conn.send(packet(DISCONNECT))
    finally:
        conn.close()
    emit({'ok': True, 'topic': args.topic, 'sha256': hashlib.sha256(payload).hexdigest()})
    return 0


def cmd_retain_get(args):
    got = []
    conn, _ = open_session(args, f'woow-ci-retain-get-{os.getpid()}', True)
    try:
        conn.send(subscribe_packet(1, args.topic, 1))
        _, body = wait_for(conn, SUBACK, args.timeout, on_publish=lambda c, f, b: ack_publish(c, f, b, got))
        granted = body[2:]
        drain(conn, got, idle=2.0, total=args.wait)
        conn.send(packet(DISCONNECT))
    finally:
        conn.close()
    retained = [m for m in got if m['topic'] == args.topic and m['retain']]
    ok = bool(retained) and (not args.expect_sha256 or retained[-1]['sha256'] == args.expect_sha256)
    emit({'ok': ok, 'granted_qos': list(granted), 'retained': retained, 'expect_sha256': args.expect_sha256})
    return 0 if ok else 1


def cmd_session_create(args):
    conn, present = open_session(args, args.client_id, False)
    try:
        conn.send(subscribe_packet(1, args.topic, 1))
        _, body = wait_for(conn, SUBACK, args.timeout)
        conn.send(packet(DISCONNECT))
    finally:
        conn.close()
    granted = list(body[2:])
    ok = granted == [1]
    emit({'ok': ok, 'client_id': args.client_id, 'session_present_at_connect': present, 'granted_qos': granted})
    return 0 if ok else 1


def cmd_session_publish(args):
    payload = args.payload.encode('utf-8')
    conn, _ = open_session(args, f'woow-ci-publisher-{os.getpid()}', True)
    try:
        conn.send(publish_packet(args.topic, payload, qos=1, retain=False, packet_id=7))
        wait_for(conn, PUBACK, args.timeout)
        conn.send(packet(DISCONNECT))
    finally:
        conn.close()
    emit({'ok': True, 'topic': args.topic, 'payload': args.payload})
    return 0


def cmd_session_check(args):
    got = []
    conn, present = open_session(args, args.client_id, False)
    try:
        drain(conn, got, idle=2.0, total=args.wait)
        conn.send(packet(DISCONNECT))
    finally:
        conn.close()
    payloads = [m['payload'] for m in got if m['topic'] == args.topic]
    want = args.expect_payload or []
    ok = present and all(p in payloads for p in want)
    emit({'ok': ok, 'client_id': args.client_id, 'session_present': present, 'received': payloads,
          'expected': want})
    return 0 if ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=1883)
    parser.add_argument('--user', default='woow')
    parser.add_argument('--password-file', required=True)
    parser.add_argument('--timeout', type=float, default=3.0)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('probe', 'steady', 'badprobe'):
        p = sub.add_parser(name)
        p.add_argument('--out', required=True)
        p.add_argument('--stop-file', required=True)
        p.add_argument('--interval', type=float, default=0.25)
        if name == 'steady':
            p.add_argument('--client-id', default='woow-ci-steady')
        if name == 'badprobe':
            p.add_argument('--wrong-password-file', required=True)
    p = sub.add_parser('retain-set')
    p.add_argument('--topic', required=True)
    p.add_argument('--payload', required=True)
    p = sub.add_parser('retain-get')
    p.add_argument('--topic', required=True)
    p.add_argument('--expect-sha256', default='')
    p.add_argument('--wait', type=float, default=5.0)
    p = sub.add_parser('session-create')
    p.add_argument('--client-id', required=True)
    p.add_argument('--topic', required=True)
    p = sub.add_parser('session-publish')
    p.add_argument('--topic', required=True)
    p.add_argument('--payload', required=True)
    p = sub.add_parser('session-check')
    p.add_argument('--client-id', required=True)
    p.add_argument('--topic', required=True)
    p.add_argument('--expect-payload', action='append')
    p.add_argument('--wait', type=float, default=5.0)
    args = parser.parse_args(argv)
    args.stop_file = getattr(args, 'stop_file', '')
    commands = {'probe': cmd_probe, 'steady': cmd_steady, 'badprobe': cmd_badprobe, 'retain-set': cmd_retain_set,
                'retain-get': cmd_retain_get, 'session-create': cmd_session_create,
                'session-publish': cmd_session_publish, 'session-check': cmd_session_check}
    try:
        return commands[args.command](args)
    except (OSError, MqttError, ValueError) as error:
        emit({'ok': False, 'error': f'{type(error).__name__}: {str(error)[:200]}'})
        return 1


if __name__ == '__main__':
    sys.exit(main())
