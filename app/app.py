import os
import subprocess
import threading
from flask import Flask, render_template, request
from flask_socketio import SocketIO, emit
import pty
import select
import termios
import struct
import fcntl

app = Flask(__name__)
app.config['SECRET_KEY'] = 'your-secret-key-here'
socketio = SocketIO(app, cors_allowed_origins="*")

# Store file descriptors for each session
sessions = {}


@app.route('/')
def index():
    return render_template('index.html')


def read_and_forward_pty_output(fd, sid):
    """Read PTY output and forward to the client via WebSocket"""
    max_read_bytes = 1024 * 20
    while True:
        try:
            socketio.sleep(0.01)
            if fd in sessions.get(sid, {}).get('fds', []):
                timeout_sec = 0
                (data_ready, _, _) = select.select([fd], [], [], timeout_sec)
                if data_ready:
                    output = os.read(fd, max_read_bytes).decode('utf-8', errors='ignore')
                    socketio.emit('pty-output', {'output': output}, room=sid)
            else:
                break
        except OSError:
            break


@socketio.on('pty-input')
def pty_input(data):
    """Write input from the client to the PTY"""
    sid = request.sid
    if sid in sessions:
        fd = sessions[sid]['fd']
        if fd:
            os.write(fd, data['input'].encode())


@socketio.on('resize')
def resize(data):
    """Resize the PTY"""
    sid = request.sid
    if sid in sessions:
        fd = sessions[sid]['fd']
        if fd:
            winsize = struct.pack('HHHH', data['rows'], data['cols'], 0, 0)
            fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)


@socketio.on('connect')
def connect():
    """Handle client connection - start a new PTY session"""
    sid = request.sid

    # Create a pseudo-terminal
    (child_pid, fd) = pty.fork()

    if child_pid == 0:
        # Child process - execute shell
        # Set the environment for better terminal compatibility
        env = os.environ.copy()
        env['TERM'] = 'xterm-256color'
        env['COLORTERM'] = 'truecolor'

        # Start bash shell
        subprocess.run(['/bin/bash', '-l'], env=env)
    else:
        # Parent process - store the session
        sessions[sid] = {
            'fd': fd,
            'child_pid': child_pid,
            'fds': [fd]
        }

        # Start thread to read PTY output
        socketio.start_background_task(target=read_and_forward_pty_output, fd=fd, sid=sid)

        print(f"New terminal session started for {sid} with PID {child_pid}")


@socketio.on('disconnect')
def disconnect():
    """Handle client disconnection - cleanup PTY session"""
    sid = request.sid
    if sid in sessions:
        fd = sessions[sid]['fd']
        child_pid = sessions[sid]['child_pid']

        # Close file descriptor
        try:
            os.close(fd)
        except:
            pass

        # Kill child process
        try:
            os.kill(child_pid, 9)
        except:
            pass

        # Remove session
        del sessions[sid]
        print(f"Terminal session ended for {sid}")


if __name__ == '__main__':
    # Get port from environment or default to 8080
    port = int(os.environ.get('DATABRICKS_APP_PORT', 8000))
    socketio.run(app, host='0.0.0.0', port=port, debug=False, allow_unsafe_werkzeug=True)
