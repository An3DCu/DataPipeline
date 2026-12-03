// Runs once, when the MongoDB volume is new.
// It makes the account the pipeline logs in with. That account can read and write the datapipeline database only.
db.getSiblingDB("datapipeline").createUser({
  user: "datapipeline",
  pwd: process.env.MONGO_APP_PASSWORD,
  roles: [{ role: "readWrite", db: "datapipeline" }],
});
