# Redis Stream: Local Setup

## Mental model

The Redis documentation explains how streams work:
[Redis Streams examples](https://redis.io/docs/latest/develop/data-types/streams/#examples).

`redis-py` is the API to use from Python.

## Local Docker setup

1. Download the Redis image from Docker Hub. This only needs to be done once.

   ```bash
   docker pull redis:latest
   ```

2. Create and start a Redis container.

   ```bash
   docker run -d \
     --name redis-local \
     -p 6379:6379 \
     redis:latest
   ```

   | Option | Meaning |
   | --- | --- |
   | `-d` | Run in the background |
   | `--name redis-local` | Name the container |
   | `-p 6379:6379` | Host port 6379 → container port 6379 |

3. Check that the Redis container is running.

   ```bash
   docker ps
   ```

4. Test Redis. This opens the Redis CLI inside the container.

   ```bash
   docker exec -it redis-local redis-cli
   ```

   Inside `redis-cli`, type `PING`. The expected reply is `PONG`. Type `exit` to leave.

## Stop and start

Stop Redis when finished testing. The container still exists; it is just stopped.

```bash
docker stop redis-local
```

Start the existing container next time.

```bash
docker start redis-local
```

Check running containers.

```bash
docker ps
```

## Cleanup

Delete the container completely. This does **not** delete the Redis image.

```bash
docker rm -f redis-local
```

Delete the Redis image too, if you also want to remove it.

```bash
docker rmi redis:latest
```

## Redis database setup

1. **Stream key:** created when `XADD` is done. The key is idempotent and can be created
   dynamically, such as when adding a new value.
2. **Consumer group:** a one-time configuration that should be done once, best done with the
   CLI. Workers can be added to the stream dynamically later.
