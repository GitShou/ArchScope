<?php
use Aws\S3\S3Client;
return function ($event) {
    $storage = new S3Client([]);
    return $storage->putObject(['Bucket' => getenv('DEST'), 'Key' => $event['key']]);
};
