
import os
import json
import time
import logging
import pika

RABBITMQ_URL = os.getenv(
    "RABBITMQ_URL",
    "amqp://todo:todo_password@rabbitmq:5672/"
)

EVENT_QUEUE = "task_events"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - EVENT SERVICE - %(levelname)s - %(message)s"
)

logger = logging.getLogger("event-service")


def process_message(channel, method, properties, body):
    try:
        event = json.loads(body.decode("utf-8"))

        logger.info("Отримано нову подію:")
        logger.info("Тип події: %s", event.get("event_type"))
        logger.info("ID завдання: %s", event.get("task_id"))
        logger.info("ID користувача: %s", event.get("user_id"))
        logger.info("Дані: %s", json.dumps(
            event.get("task"),
            ensure_ascii=False
        ))

        channel.basic_ack(delivery_tag=method.delivery_tag)

    except Exception:
        logger.exception("Помилка обробки повідомлення")
        channel.basic_nack(
            delivery_tag=method.delivery_tag,
            requeue=False
        )


def main():
    while True:
        connection = None

        try:
            logger.info("Підключення до RabbitMQ...")

            parameters = pika.URLParameters(RABBITMQ_URL)
            connection = pika.BlockingConnection(parameters)

            channel = connection.channel()

            channel.queue_declare(
                queue=EVENT_QUEUE,
                durable=True
            )

            channel.basic_qos(prefetch_count=1)

            channel.basic_consume(
                queue=EVENT_QUEUE,
                on_message_callback=process_message
            )

            logger.info("Event Service запущено. Очікування подій...")
            channel.start_consuming()

        except Exception:
            logger.exception(
                "Помилка з'єднання з RabbitMQ. Повтор через 5 секунд."
            )
            time.sleep(5)

        finally:
            if connection is not None and connection.is_open:
                connection.close()


if __name__ == "__main__":
    main()
