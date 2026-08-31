# CTF City

**Licence: Freeware** CTF City is freeware. You're free to download it,
run it, modify it, and pass it on. Educational and hobby use is exactly what it's for.

Note that this applies to my code only. CTFd, Flask, Docker and RPi.GPIO carry their own
licences, which are more permissive than this one.

---

CTFd plugin that fires off physical hardware when someone solves a challenge. You map a
challenge to a bit of Python, and a Raspberry Pi runs it. Buzzer, LEDs, relay, whatever you've
got wired up.

Final year project, Danielius Geicius, C00275305.

## What's in the repo

ctf_city/                 the plugin, goes in CTFd/CTFd/plugins/
    __init__.py
    config.json
    requirements.txt
    templates/ 
     admin.html

     pi_client.py              goes on the Pi
     
     README.md                 Modern day litriture

Two halves. The ctf_city folder goes on whatever machine runs CTFd, pi_client.py goes on
each Raspberry Pi. They talk to each other over your local network.

## How it works

You map Challenge #2 to Pi "r3" and a script. When the challenge fires, CTFd POSTs the script
to the Pi at port 5001, the Pi strips out any imports, and runs it. Buzzer goes off.

The Pi registers itself with CTFd when it starts and pings every 10 seconds, so the admin page
knows which Pis are actually alive.

## What you need

CTFd side: a working CTFd (I used the Docker Compose one) and requests.

Pi side: Raspberry Pi OS, Python 3, and flask, requests, RPi.GPIO. Has to be on the same
network as the CTFd box.

I ran mine on Windows with Docker under WSL2. That works, but it's worth knowing WSL2 sits
behind its own NAT with an IP that isn't your laptop's LAN address, and traffic in both
directions has to cross that. The Pi has to reach CTFd, and CTFd has to reach the Pi back on
port 5001, so a setup where the Pi can register fine but scripts never arrive is usually WSL
networking rather than anything in the plugin. On native Linux none of this comes up.

If you're on WSL and things aren't connecting, netsh interface portproxy on the Windows side
will forward the port into WSL, and you may need a Windows Firewall rule for it too. Mirrored
networking mode in newer WSL versions avoids the whole problem if your version supports it.

## Setting up CTFd

Clone the repo somewhere. Doesn't matter where, you're only copying one folder out of it:

    git clone https://github.com/Wilno-py/ctf-city.git
    cd ctf-city


Copy the plugin folder into your CTFd install. It's the ctf_city folder you want, not the repo
root:

    cp -r ctf_city/ ~/CTFd/CTFd/plugins/

Adjust the path if your CTFd lives somewhere other than ~/CTFd. You should end up with
~/CTFd/CTFd/plugins/ctf_city/__init__.py sitting there. Note the doubled CTFd/CTFd, that's
correct, the repo has a folder of the same name inside it.

Make the data directory. Do this before you start CTFd, not after. The plugin folder gets
mounted read-only in the container so mappings can't live there, they go in uploads instead:

    sudo mkdir -p ~/CTFd/.data/CTFd/uploads/ctf_city
    sudo chmod 777 ~/CTFd/.data/CTFd/uploads/ctf_city

Restart:

    cd ~/CTFd
    docker-compose restart

Check it actually loaded:

    docker-compose logs ctfd | grep ctf_city

Look for ctf_city Plugin loaded successfully.

Admin page is at:

    http://<your-ctfd-host>/plugins/ctf_city/

The prefix is set in three places, the blueprint's url_prefix in __init__.py, the API
constant in admin.html, and PLUGIN_API in pi_client.py. They all have to match. If they
drift apart the admin page still loads but every button on it 404s, and the Pi registers into
nothing.

## Setting up a Pi

Get pi_client.py onto the Pi. Cloning is easiest if the Pi has internet:

    git clone https://github.com/Wilno-py/ctf-city.git
    cd ctf-city


Then the dependencies:

    pip install flask requests RPi.GPIO

Run it with sudo, GPIO won't work otherwise:

    sudo python3 pi_client.py

It asks for a Pi ID , the CTFd host IP  and port (8000). If it worked
you'll see it register and start listening.

From the CTFd machine, check you can reach it:

    In the plugin page you will see <Pi ID> in the connected Pis box in green.


## Using it

Open the Pi script manager page, find your challenge, pick a Pi from the dropdown (only registered ones
show up), write your script, hit Save. Test fires it straight away without anyone solving
anything, which is how you'll do most of your debugging.

Two checkboxes per mapping. Enabled turns it off without deleting it. Replayable, if you turn it
off, means the script only runs on the first solve instead of every one.

Mappings stick around between restarts.

Once a mapping is saved, a real solve fires it. The plugin listens on the Solves table with a
SQLAlchemy event rather than polling the API, so there's nothing extra to run and no token to
manage. It queues the challenge id when the row goes in and only fires after the transaction
commits, so a solve that gets rolled back can't set off the hardware. Because it hooks the
database rather than a challenge type, it works for standard, dynamic, or any custom challenge
type you add later without touching the plugin.

## Writing scripts

GPIO and time are already imported for you. Don't add import lines, they get stripped out
before the script runs. Anything that takes more than 30 seconds gets killed.

Everything below uses GPIO.BOARD, so those are physical pin numbers. Pinout: https://pinout.xyz/

Blink some LEDs:

```python
GPIO.setwarnings(False)
GPIO.setmode(GPIO.BOARD)
GPIO.setup(16, GPIO.OUT)

for i in range(5):
    GPIO.output(16, GPIO.HIGH)
    time.sleep(0.5)
    GPIO.output(16, GPIO.LOW)
    time.sleep(0.5)
```

Buzzer, steady tone. A passive buzzer needs PWM. If you just set the pin HIGH you get one click
and nothing else, which took me a while to figure out:

```python
GPIO.setwarnings(False)
GPIO.setmode(GPIO.BOARD)
GPIO.setup(12, GPIO.OUT)

buzzer = GPIO.PWM(12, 2000)
buzzer.start(50)
time.sleep(10)
buzzer.stop()
```

Same thing but pulsing, sounds more like an alarm:

```python
GPIO.setwarnings(False)
GPIO.setmode(GPIO.BOARD)
GPIO.setup(12, GPIO.OUT)

buzzer = GPIO.PWM(12, 2000)

for i in range(10):
    buzzer.start(50)
    time.sleep(0.5)
    buzzer.stop()
    time.sleep(0.5)
```

You can also split it across two challenges so one turns something on and a later one turns it
off. Good for a "you tripped the alarm, now go shut it down" setup:

```python
# challenge A, alarm on
GPIO.setwarnings(False)
GPIO.setmode(GPIO.BOARD)
GPIO.setup(16, GPIO.OUT)
GPIO.output(16, GPIO.HIGH)
time.sleep(1800)
```

```python
# challenge B, alarm off
GPIO.setwarnings(False)
GPIO.setmode(GPIO.BOARD)
GPIO.setup(16, GPIO.OUT)
GPIO.output(16, GPIO.LOW)
```

Put GPIO.setwarnings(False) in all of them. Without it you get a RuntimeWarning every single
time a script runs on a pin that's already set up.

## Routes

Everything sits under /plugins/ctf_city.

Route  -- What it does 

/ -- admin page 
/api/config -- settings 
/api/challenges -- challenge list from CTFd 
/api/mappings -- all mappings 
/api/mappings/<id>/save -- save one 
/api/mappings/<id>/delete -- delete one
/api/pis -- registered Pis 
/api/pi/register -- Pi registers itself 
/api/pi/<id>/heartbeat -- Pi keepalive 
/api/ping/<id> -- health check a Pi 
/api/test/<id> -- fire a mapping manually 
/api/webhook/solve -- solve notification, POST, for external systems 
/api/live-state -- Pis and mappings in one call 

Save, delete and test are all GET, which isn't what you'd normally do. CTFd's CSRF protection
kept rejecting POST and DELETE from the plugin's own page and I couldn't get the token working,
so I moved them to GET, which isn't checked. They're still behind @admins_only. It's a
workaround, not something I'd defend.

## Where the data lives

Three JSON files, created on first run. Inside the container they're in /var/uploads/ctf_city/,
on the host that's ~/CTFd/.data/CTFd/uploads/ctf_city/.

ctf_city_mappings.json has the challenge-to-script mappings, ctf_city_pis.json has the Pis
and their IPs, ctf_city_config.json has settings.

Worth backing the mappings one up once you've built a few challenges:

    cp ~/CTFd/.data/CTFd/uploads/ctf_city/ctf_city_mappings.json ~/mappings_backup.json

## When it doesn't work

**Admin page 404s.** Check all three files agree on the prefix, see the note above. If
that's right, check the plugin loaded at all with the grep command above.

**Some other route 404s.** List what Flask actually registered:

    docker-compose exec ctfd python3 -c "
    from CTFd import create_app
    app = create_app()
    with app.app_context():
        for rule in app.url_map.iter_rules():
            if 'ctf_city' in rule.rule:
                print(rule.rule, rule.methods)
    "

If a route you wrote isn't in that list, there's a syntax error in __init__.py. Nine times out
of ten it's two decorators that ended up on the same line, or you've got the same function
defined twice and the second one is quietly winning.

**Pi says offline.** Is pi_client.py still running (ps aux | grep pi_client)? Can you curl
its /status from the CTFd machine? If the curl hangs, it's the firewall.

**Script runs but nothing happens.** The Pi terminal prints [OUT] and [ERR] for every run,
start there. Then:

Are you using the physical pin number? With GPIO.BOARD, pin 12 is GPIO 18. They're different
numbers and it's very easy to use the wrong one.

Not everything is a GPIO pin. 6, 9, 14, 20, 25, 30, 34 and 39 are ground. 1, 2, 4 and 17 are
power. You can't drive any of them.
Buzzer clicking once instead of buzzing means you need PWM.
Try the component on a 5V pin first to prove the wiring's fine before blaming the code.

**Buzzer stutters.** You've clicked Test more than once and now several scripts are fighting
over the same pin. Wait for one to finish before clicking again.

**RuntimeWarning: This channel is already in use.** Doesn't break anything, add
GPIO.setwarnings(False).

## Safety

Same guidelines as the rest of the project:

- Someone should be supervising whenever the city's running.
- Don't touch the electronics or anything that moves while it's powered.
- Keep the wiring tidy, secured and enclosed.
- Jeopardy-style, one team at a time, otherwise events pile up on top of each other.
- Keep CTFd locked down. An unauthorised solve sets off real hardware.

## Things it doesn't do

Solves fire automatically, but nothing queues them. Several people solving the same challenge at
once will overlap on the same GPIO.

One script per challenge. You can't fire two Pis off a single solve.