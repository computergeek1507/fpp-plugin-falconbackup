<?php
// REST endpoints, served by FPP at /api/plugin/fpp-plugin-falconbackup/<endpoint>
//
//   GET  status      progress, the controllers and their backups
//   POST run         {"action":"find"}, {"action":"backup"} or {"action":"backup","id":".."}
//   POST add         {"ip":"..","via":".."}  via: address of the FPP it is behind, or empty. Kept only if it answers
//   POST remove      {"id":".."}             forget a controller and delete its backups
//   POST delete      {"id":"..","file":".."} delete one backup
//   GET  download    ?id=..&file=..
//   GET  latest.zip  newest backup of every controller and FPP
//
// Every function here is prefixed falconbackup so it can't clash with FPP's own.

function getEndpointsfpppluginfalconbackup() {
    return array(
        array('method' => 'GET',  'endpoint' => 'status',     'callback' => 'falconbackupApiStatus'),
        array('method' => 'POST', 'endpoint' => 'run',        'callback' => 'falconbackupApiRun'),
        array('method' => 'POST', 'endpoint' => 'add',        'callback' => 'falconbackupApiAdd'),
        array('method' => 'POST', 'endpoint' => 'remove',     'callback' => 'falconbackupApiRemove'),
        array('method' => 'POST', 'endpoint' => 'delete',     'callback' => 'falconbackupApiDelete'),
        array('method' => 'GET',  'endpoint' => 'download',   'callback' => 'falconbackupApiDownload'),
        array('method' => 'GET',  'endpoint' => 'latest.zip', 'callback' => 'falconbackupApiLatestZip'),
    );
}

function falconbackupDataDir() {
    global $settings;
    $media = isset($settings['mediaDirectory']) ? $settings['mediaDirectory'] : '/home/fpp/media';
    $dir = $media . '/plugindata/fpp-plugin-falconbackup';
    if (!is_dir($dir)) {
        @mkdir($dir, 0775, true);
    }
    return $dir;
}

function falconbackupRead($name) {
    $file = falconbackupDataDir() . '/' . $name;
    $data = is_file($file) ? json_decode(file_get_contents($file), true) : null;
    return is_array($data) ? $data : array();
}

function falconbackupWrite($name, $data) {
    $file = falconbackupDataDir() . '/' . $name;
    return file_put_contents("$file.new", json_encode($data, JSON_PRETTY_PRINT)) !== false && rename("$file.new", $file);
}

// Is $pid our script, and not something else that was given the same number?
function falconbackupIsRunning($pid) {
    $cmdline = $pid > 0 ? @file_get_contents('/proc/' . intval($pid) . '/cmdline') : false;
    return $cmdline !== false && strpos($cmdline, 'falconbackup.py') !== false;
}

function falconbackupReadStatus() {
    $st = falconbackupRead('status.json');
    if (!isset($st['state'])) {
        return array('state' => 'idle', 'notes' => array(), 'fpps' => array());
    }
    // A run whose process is gone (reboot, kill -9) is not still running.
    if ($st['state'] == 'running' && !falconbackupIsRunning($st['pid'])) {
        $st['state'] = 'failed';
        $st['message'] = 'It was interrupted.';
    }
    return $st;
}

function falconbackupError($msg, $code = 400) {
    http_response_code($code);
    return json(array('status' => 'ERROR', 'message' => $msg));
}

function falconbackupInput() {
    $in = json_decode(file_get_contents('php://input'), true);
    return is_array($in) ? $in : array();
}

function falconbackupText($in, $key) {
    return isset($in[$key]) && is_string($in[$key]) ? trim($in[$key]) : '';
}

// The backup folder of a controller, or '' if $id is not one.
function falconbackupFolder($id) {
    if (!preg_match('/^[A-Za-z0-9][A-Za-z0-9._-]*$/', $id) || strpos($id, '..') !== false) return '';
    return falconbackupDataDir() . '/backups/' . $id;
}

// Backups in a folder, newest first. Names end in YYYYmmdd-HHMMSS.json.
function falconbackupFiles($folder) {
    $files = array();
    foreach (is_dir($folder) ? scandir($folder) : array() as $f) {
        if (preg_match('/^[A-Za-z0-9_-]+_(\d{8}-\d{6})\.json$/', $f, $m)) {
            $files[] = array('file' => $f, 'stamp' => $m[1], 'size' => filesize("$folder/$f"));
        }
    }
    usort($files, function ($a, $b) { return strcmp($b['stamp'], $a['stamp']); });
    return $files;
}

// Path of one existing backup, or '' if there is no such backup.
function falconbackupFile($id, $file) {
    $folder = falconbackupFolder($id);
    foreach ($folder == '' ? array() : falconbackupFiles($folder) as $f) {
        if ($f['file'] === $file) return "$folder/$file";
    }
    return '';
}

function falconbackupStart($args) {
    global $settings;
    $port = isset($settings['HTTPPort']) ? intval($settings['HTTPPort']) : 80;
    if ($port < 1 || $port > 65535) $port = 80;
    $dir = falconbackupDataDir();
    array_push($args, '--port', (string)$port, '--data', $dir);

    @unlink($dir . '/status.json');
    $cmd = 'python3 ' . escapeshellarg(__DIR__ . '/scripts/falconbackup.py');
    foreach ($args as $arg) {
        $cmd .= ' ' . escapeshellarg($arg);
    }
    $log = $settings['logDirectory'] . '/plugin-fpp-plugin-falconbackup.log';
    // Detach so the run outlives this request.
    exec('PYTHONUTF8=1 nohup ' . $cmd . ' >> ' . escapeshellarg($log) . ' 2>&1 & echo $!', $out);
    $pid = isset($out[0]) ? intval($out[0]) : 0;

    // Wait for the first status file, so the page sees "running" straight away.
    for ($i = 0; $i < 50; $i++) {
        usleep(100000);
        if (is_file($dir . '/status.json')) {
            return json(array('status' => 'OK', 'pid' => $pid));
        }
        if (!file_exists("/proc/$pid")) break;
    }
    return falconbackupError('It did not start; see plugin-fpp-plugin-falconbackup.log', 500);
}

function falconbackupBusy() {
    $st = falconbackupReadStatus();
    return $st['state'] == 'running';
}

function falconbackupApiStatus() {
    $st = falconbackupReadStatus();
    $st['controllers'] = array();
    foreach (falconbackupRead('controllers.json') as $id => $c) {
        $c['id'] = (string)$id;
        $folder = falconbackupFolder($c['id']);
        $c['backups'] = $folder == '' ? array() : falconbackupFiles($folder);
        $st['controllers'][] = $c;
    }
    usort($st['controllers'], function ($a, $b) { return strnatcasecmp($a['name'], $b['name']); });
    return json($st);
}

function falconbackupApiRun() {
    if (falconbackupBusy()) return falconbackupError('Already running');
    $in = falconbackupInput();
    $action = falconbackupText($in, 'action');
    if ($action == 'find') return falconbackupStart(array('--find'));
    if ($action != 'backup') return falconbackupError('Unknown action');
    if (!isset($in['id'])) return falconbackupStart(array());
    $id = falconbackupText($in, 'id');
    if (!array_key_exists($id, falconbackupRead('controllers.json'))) return falconbackupError('Unknown controller');
    return falconbackupStart(array('--id', $id));
}

function falconbackupApiAdd() {
    if (falconbackupBusy()) return falconbackupError('Wait for the current run to finish');
    $in = falconbackupInput();
    $ip = falconbackupText($in, 'ip');
    $via = falconbackupText($in, 'via');
    $ok = '/^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:\d{1,5})?$/D';
    if (!preg_match($ok, $ip) || ($via != '' && !preg_match($ok, $via))) {
        return falconbackupError('Enter an IP address or hostname');
    }
    return falconbackupStart(array('--find', '--add', $ip, '--via', $via));
}

function falconbackupApiRemove() {
    if (falconbackupBusy()) return falconbackupError('Wait for the current run to finish');
    $id = falconbackupText(falconbackupInput(), 'id');
    $known = falconbackupRead('controllers.json');
    $folder = falconbackupFolder($id);
    if ($folder == '' || !isset($known[$id])) return falconbackupError('Unknown controller', 404);
    foreach (falconbackupFiles($folder) as $f) {
        unlink($folder . '/' . $f['file']);
    }
    @rmdir($folder);
    unset($known[$id]);
    falconbackupWrite('controllers.json', (object)$known);
    return json(array('status' => 'OK'));
}

function falconbackupApiDelete() {
    if (falconbackupBusy()) return falconbackupError('Wait for the current run to finish');
    $in = falconbackupInput();
    $path = falconbackupFile(falconbackupText($in, 'id'), falconbackupText($in, 'file'));
    if ($path == '' || !unlink($path)) return falconbackupError('No such backup', 404);
    return json(array('status' => 'OK'));
}

function falconbackupSend($path, $type, $name) {
    header('Content-Type: ' . $type);
    header('Content-Disposition: attachment; filename="' . $name . '"');
    header('Content-Length: ' . filesize($path));
    readfile($path);
}

function falconbackupApiDownload() {
    $path = falconbackupFile(falconbackupText($_GET, 'id'), falconbackupText($_GET, 'file'));
    if ($path == '') return falconbackupError('No such backup', 404);
    falconbackupSend($path, 'application/json', basename($path));
    exit(0);
}

function falconbackupApiLatestZip() {
    $tmp = tempnam(sys_get_temp_dir(), 'falconbackup');
    $zip = new ZipArchive();
    $zip->open($tmp, ZipArchive::CREATE | ZipArchive::OVERWRITE);
    $used = array();
    foreach (falconbackupRead('controllers.json') as $id => $c) {
        $folder = falconbackupFolder((string)$id);
        $files = $folder == '' ? array() : falconbackupFiles($folder);
        if (!$files) continue;
        // Named as the ControllerBackup app names them: Name_IP.json, and for an
        // FPP one file each for its inputs, pixel strings, other outputs and panels.
        $name = substr($files[0]['file'], 0, -21);
        if (isset($used[$name])) $name .= '_' . $id;    // same name and address behind two FPPs
        $used[$name] = true;
        $path = $folder . '/' . $files[0]['file'];
        if (!isset($c['kind']) || $c['kind'] != 'fpp') {
            $zip->addFile($path, $name . '.json');
            continue;
        }
        $parts = json_decode(file_get_contents($path));     // objects, so {} stays {}
        $names = array('ci-universes' => '_inputs', 'co-other' => '_out_serials', 'channeloutputs' => '_out_panels',
            'co-bbbStrings' => '_out_pixels',
            'co-pixelStrings' => isset($parts->{'co-bbbStrings'}) ? '_out_pixels_pi' : '_out_pixels');
        foreach ($names as $key => $suffix) {
            if (isset($parts->$key)) {
                $zip->addFromString($name . $suffix . '.json', json_encode($parts->$key, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE | JSON_PRESERVE_ZERO_FRACTION));
            }
        }
    }
    if (!$used) {
        @unlink($tmp);
        return falconbackupError('No backups yet', 404);
    }
    $zip->close();
    falconbackupSend($tmp, 'application/zip', 'falcon-backups-' . date('Ymd-His') . '.zip');
    unlink($tmp);
    exit(0);
}
?>
