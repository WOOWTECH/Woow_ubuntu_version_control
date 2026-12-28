<?php
// ncprobe.php: a probe that runs inside the Nextcloud app container during the update-path CI run:
//
//   podman exec -i -u www-data nextcloud-app php -- <mode> <seconds> <interval> <stop file> < ncprobe.php
//
// It measures what every Nextcloud request needs besides Apache and PHP: the database and Redis.
//   name    connect to nextcloud-db:5432 and nextcloud-redis:6379 by name (getaddrinfo, as PDO and phpredis do)
//   ip      the same by the addresses looked up once at the start (no name lookup per attempt)
//   lookup  only the A-record lookup of both names (gethostbyname), no connection
// A connection counts when the server answers a request that needs no credentials within 5 s (PostgreSQL: the
// 8-byte SSLRequest, answered with N or S; Redis: PING, answered with +PONG or -NOAUTH). One JSON line per attempt:
//   {"probe": "<mode>-<db|redis>", "t": <start, epoch seconds>, "ok": <bool>, "ms": <duration>, "err": "<reason>"}
// It stops after <seconds>, or when <stop file> exists inside the container. Nothing else is read or written.
// CI only (a throwaway GitHub-hosted runner).

$mode = $argv[1] ?? 'name';
$seconds = (float) ($argv[2] ?? 300);
$interval = (float) ($argv[3] ?? 1.0);
$stop = $argv[4] ?? '/tmp/ncprobe.stop';

$targets = [
    'db' => ['nextcloud-db', 5432, pack('NN', 8, 80877103)],
    'redis' => ['nextcloud-redis', 6379, "PING\r\n"],
];
$address = [];
foreach ($targets as $key => $target) {
    $address[$key] = $target[0];
    if ($mode === 'ip') {
        $ip = gethostbyname($target[0]);
        $address[$key] = ($ip === $target[0]) ? '' : $ip;
    }
}

function attempt(string $host, int $port, string $hello): array
{
    if ($host === '') {
        return [false, 'no address'];
    }
    $errno = 0;
    $errstr = '';
    $socket = @stream_socket_client('tcp://' . $host . ':' . $port, $errno, $errstr, 30.0);
    if ($socket === false) {
        return [false, 'connect: ' . substr((string) $errstr, 0, 80)];
    }
    stream_set_timeout($socket, 5);
    $result = [false, 'no answer'];
    if (@fwrite($socket, $hello) === false) {
        $result = [false, 'write failed'];
    } else {
        $reply = @fread($socket, 1);
        if (is_string($reply) && $reply !== '') {
            $result = [true, ''];
        }
    }
    fclose($socket);
    return $result;
}

$end = microtime(true) + $seconds;
while (microtime(true) < $end && !file_exists($stop)) {
    foreach ($targets as $key => $target) {
        $started = microtime(true);
        if ($mode === 'lookup') {
            $ok = gethostbyname($target[0]) !== $target[0];
            $err = $ok ? '' : 'not resolved';
        } else {
            [$ok, $err] = attempt($address[$key], $target[1], $target[2]);
        }
        echo json_encode([
            'probe' => $mode . '-' . $key,
            't' => round($started, 3),
            'ok' => $ok,
            'ms' => (int) round((microtime(true) - $started) * 1000),
            'err' => $err,
        ]), "\n";
    }
    usleep((int) ($interval * 1000000));
}
